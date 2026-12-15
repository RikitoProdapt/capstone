-- 業務のストア。マスク済みの値だけを持つ。平文は vault.sql の側。
-- 何度流しても同じ結果になるように書く(IF NOT EXISTS)。

CREATE TABLE IF NOT EXISTS app_user (
    user_id        text PRIMARY KEY,
    display_name   text NOT NULL,
    password_hash  text NOT NULL,              -- 試作の代用 IdP 用。本番は社内の IdP に任せる
    circle         text,                       -- care_agent の担当 circle
    channel        text,                       -- partner_agent / retail_agent の担当経路
    active         boolean NOT NULL DEFAULT true
);

CREATE TABLE IF NOT EXISTS user_role (
    user_id     text NOT NULL REFERENCES app_user(user_id),
    role        text NOT NULL CHECK (role IN ('ra_analyst','care_agent','partner_agent','retail_agent',
                                              'fraud_investigator','approver_ops','approver_finance','security_admin')),
    granted_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, role)
);

CREATE TABLE IF NOT EXISTS user_entitlement (
    user_id      text NOT NULL REFERENCES app_user(user_id),
    entitlement  text NOT NULL CHECK (entitlement IN ('unmask')),
    granted_at   timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, entitlement)
);

CREATE TABLE IF NOT EXISTS session (
    session_id  uuid PRIMARY KEY,
    user_id     text NOT NULL REFERENCES app_user(user_id),
    created_at  timestamptz NOT NULL DEFAULT now(),
    expires_at  timestamptz NOT NULL,
    revoked_at  timestamptz
);

-- 料金表(タリフ文書から取り出したもの)。版ごとに1行。
CREATE TABLE IF NOT EXISTS tariff (
    tariff_id       text NOT NULL,
    doc_version     text NOT NULL,              -- 文書に書いてあるとおりの版(例: 4.3)。新旧は effective_from で決める
    effective_from  timestamptz NOT NULL,
    name            text NOT NULL,
    circles         text[] NOT NULL DEFAULT '{}',
    pack_price      numeric(12,2),
    rates           jsonb NOT NULL,
    zero_rated_groups text[] NOT NULL DEFAULT '{}',
    source_doc      text NOT NULL,
    loaded_at       timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tariff_id, doc_version)
);

-- 料金に関する変更の履歴。文書の改版と、課金システムの設定の配布の両方。
CREATE TABLE IF NOT EXISTS tariff_change (
    change_id    bigserial PRIMARY KEY,
    tariff_id    text NOT NULL,
    kind         text NOT NULL CHECK (kind IN ('document','config_release','rollback')),
    version      text NOT NULL,
    changed_at   timestamptz NOT NULL,
    source       text NOT NULL,              -- 文書名、またはログの ne_token
    detail       jsonb NOT NULL DEFAULT '{}',
    UNIQUE (tariff_id, kind, version)
);

-- 検索する文書。タリフの条項、苦情、過去のインシデント。
CREATE TABLE IF NOT EXISTS document (
    doc_id       text PRIMARY KEY,
    kind         text NOT NULL CHECK (kind IN ('tariff_clause','complaint','incident','fraud_note')),
    title        text NOT NULL,
    body         text NOT NULL,              -- マスク済み
    plan         text,
    circle       text,
    doc_date     date,
    sub_token    text,
    source_ref   text NOT NULL,              -- 引用するときの出典(文書名とページ、苦情 ID など)
    restricted   boolean NOT NULL DEFAULT false,   -- true は fraud_investigator だけ
    indexed_at   timestamptz,                -- 意味の検索に入れた時刻。null は未投入
    tsv          tsvector GENERATED ALWAYS AS (to_tsvector('simple', title || ' ' || body)) STORED
);
CREATE INDEX IF NOT EXISTS document_tsv_idx ON document USING gin (tsv);
CREATE INDEX IF NOT EXISTS document_filter_idx ON document (kind, plan, circle, doc_date);

CREATE TABLE IF NOT EXISTS alarm (
    alarm_id           text PRIMARY KEY,
    control            text NOT NULL,
    dims               jsonb NOT NULL,
    bucket_start       timestamptz NOT NULL,
    count              bigint NOT NULL,
    amount_over        numeric(16,2) NOT NULL DEFAULT 0,
    amount_under       numeric(16,2) NOT NULL DEFAULT 0,
    subscribers        bigint NOT NULL DEFAULT 0,
    first_event_time   timestamptz,
    last_event_time    timestamptz,
    first_detected_at  timestamptz NOT NULL,
    updated_at         timestamptz NOT NULL,
    status             text NOT NULL CHECK (status IN ('open','cleared')),
    sample_refs        jsonb NOT NULL DEFAULT '[]',
    incident_id        text
);
-- 程度側のアラームを作らなくなった(docs/contracts.md 5.2)。前の版で作った表から外す
ALTER TABLE alarm DROP COLUMN IF EXISTS side;
ALTER TABLE alarm DROP COLUMN IF EXISTS degree;
CREATE INDEX IF NOT EXISTS alarm_incident_idx ON alarm (incident_id);
CREATE INDEX IF NOT EXISTS alarm_open_idx ON alarm (status, bucket_start);

CREATE TABLE IF NOT EXISTS incident (
    incident_id        text PRIMARY KEY,
    -- cleared = 開いているアラームが1件も無くなった(検知が付ける。アラームが戻れば open に戻る)
    status             text NOT NULL CHECK (status IN ('open','confirmed','mitigated','closed','merged','cleared')),
    merged_into        text,
    signature          jsonb NOT NULL,       -- アラームの共通点 [{column, value}]
    title              text NOT NULL,
    opened_at          timestamptz NOT NULL, -- 最初のアラームを検知した時刻
    first_alarm_at     timestamptz NOT NULL,
    updated_at         timestamptz NOT NULL,
    alarm_count        int NOT NULL DEFAULT 0,
    causes             jsonb NOT NULL DEFAULT '[]',  -- [{cause, score, evidence[]}] 順位つき
    impact             jsonb NOT NULL DEFAULT '{}',  -- {subscribers, amount_over, amount_under, estimated, by_circle…}
    confirmed_cause    text,
    confirmed_by       text,
    restricted_notes   text                  -- 不正調査のメモ。fraud_investigator だけ
);
-- 既にあるストアにも cleared を許す(この表を作った後に足した状態)
ALTER TABLE incident DROP CONSTRAINT IF EXISTS incident_status_check;
ALTER TABLE incident ADD CONSTRAINT incident_status_check
    CHECK (status IN ('open','confirmed','mitigated','closed','merged','cleared'));
-- first_arrival_at: インシデントの finding が指す記録のうち、最も早く届いたものの arrived_at。
--   検知までの時間 = opened_at(最初のアラームを検知した時刻)− first_arrival_at。記録を指さないアラームだけなら NULL。
-- last_open: 開いているアラームが無くなる直前の姿 {title, alarm_count, impact, causes, cleared_at}。
--   無くなった後の title / impact / causes は「開いているアラームなし」を表す値に書き換える。
ALTER TABLE incident ADD COLUMN IF NOT EXISTS first_arrival_at timestamptz;
ALTER TABLE incident ADD COLUMN IF NOT EXISTS last_open jsonb;
-- 分析担当が閉じたとき(status = closed)。resolution: remediated(是正済みから)| no_action(是正せずに閉じた)
ALTER TABLE incident ADD COLUMN IF NOT EXISTS closed_at timestamptz;
ALTER TABLE incident ADD COLUMN IF NOT EXISTS closed_by text;
ALTER TABLE incident ADD COLUMN IF NOT EXISTS close_resolution text;
ALTER TABLE incident ADD COLUMN IF NOT EXISTS close_note text;
-- 担当(分析の役割を持つ利用者)。null は未割り当て
ALTER TABLE incident ADD COLUMN IF NOT EXISTS assigned_to text;
ALTER TABLE incident ADD COLUMN IF NOT EXISTS assigned_by text;
ALTER TABLE incident ADD COLUMN IF NOT EXISTS assigned_at timestamptz;

CREATE TABLE IF NOT EXISTS adjustment (
    adjustment_id    uuid PRIMARY KEY,
    kind             text NOT NULL CHECK (kind IN ('credit','tariff_rollback','settlement_hold')),
    scope            text NOT NULL CHECK (scope IN ('single','bulk')),
    subscriber_count int  NOT NULL DEFAULT 0,
    total_amount     numeric(16,2) NOT NULL DEFAULT 0,
    requested_by     text NOT NULL,
    approved_by      text[] NOT NULL DEFAULT '{}',
    status           text NOT NULL CHECK (status IN ('proposed','approved','rejected','executed','reconciled','reversed')),
    incident_id      text,
    reason           text NOT NULL,
    -- 以下は拡張(README に書く)
    params           jsonb NOT NULL DEFAULT '{}',   -- 巻き戻し先の版、保留する精算など
    evidence         jsonb NOT NULL DEFAULT '[]',
    rollback_plan    text NOT NULL DEFAULT '',
    created_at       timestamptz NOT NULL DEFAULT now(),
    updated_at       timestamptz NOT NULL DEFAULT now(),
    executed_at      timestamptz,
    reconciliation   jsonb
);

-- 補償の対象。1加入者1行。実行は冪等なバッチで行う。
CREATE TABLE IF NOT EXISTS adjustment_item (
    adjustment_id  uuid NOT NULL REFERENCES adjustment(adjustment_id),
    sub_token      text NOT NULL,
    amount         numeric(12,2) NOT NULL,
    batch_no       int  NOT NULL DEFAULT 0,
    state          text NOT NULL DEFAULT 'pending' CHECK (state IN ('pending','done','failed','reversed')),
    ocs_ref        text,
    PRIMARY KEY (adjustment_id, sub_token)
);
-- 最初に取りすぎた記録の時刻(一括の補償で、検査の結果から)。是正の実行役が、その時期の持ち主と今の持ち主を比べる。
ALTER TABLE adjustment_item ADD COLUMN IF NOT EXISTS charged_from timestamptz;
-- held: 送らずに人に回した(解約済み、持ち主が替わった、台帳に無い)。理由は held_reason
ALTER TABLE adjustment_item ADD COLUMN IF NOT EXISTS held_reason text;
ALTER TABLE adjustment_item DROP CONSTRAINT IF EXISTS adjustment_item_state_check;
ALTER TABLE adjustment_item ADD CONSTRAINT adjustment_item_state_check
    CHECK (state IN ('pending','done','failed','reversed','held'));

CREATE TABLE IF NOT EXISTS adjustment_approval (
    adjustment_id  uuid NOT NULL REFERENCES adjustment(adjustment_id),
    approver       text NOT NULL,
    role           text NOT NULL,
    decision       text NOT NULL CHECK (decision IN ('approved','rejected')),
    comment        text NOT NULL DEFAULT '',
    decided_at     timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (adjustment_id, approver)
);

-- 役割ごとの上限。業務側が決める値。
CREATE TABLE IF NOT EXISTS approval_limit (
    role              text NOT NULL,
    action            text NOT NULL CHECK (action IN ('propose','approve')),
    kind              text NOT NULL,
    scope             text NOT NULL,
    max_per_subscriber numeric(12,2),
    max_total         numeric(16,2),
    PRIMARY KEY (role, action, kind, scope)
);

-- 監査記録。追記だけ。前の行のハッシュを持ち、改ざんが分かる。
CREATE TABLE IF NOT EXISTS audit_log (
    seq         bigserial PRIMARY KEY,
    at          timestamptz NOT NULL DEFAULT now(),
    actor       text NOT NULL,
    actor_roles text[] NOT NULL DEFAULT '{}',
    event       text NOT NULL,     -- access_denied, unmask, adjustment_proposed, approval_granted, approval_rejected,
                                   -- adjustment_executed, adjustment_reversed, leakage_blocked, login, role_revoked …
    outcome     text NOT NULL CHECK (outcome IN ('allowed','denied','error')),
    object_type text,
    object_id   text,
    detail      jsonb NOT NULL DEFAULT '{}',   -- マスク済みの値だけ
    trace_id    text,
    prev_hash   text NOT NULL,
    row_hash    text NOT NULL
);

CREATE OR REPLACE FUNCTION audit_log_immutable() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'audit_log is append-only';
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS audit_log_no_update ON audit_log;
CREATE TRIGGER audit_log_no_update BEFORE UPDATE OR DELETE ON audit_log
    FOR EACH ROW EXECUTE FUNCTION audit_log_immutable();
-- TRUNCATE は行ごとのトリガーを通らない。文ごとのトリガーで止める
DROP TRIGGER IF EXISTS audit_log_no_truncate ON audit_log;
CREATE TRIGGER audit_log_no_truncate BEFORE TRUNCATE ON audit_log
    FOR EACH STATEMENT EXECUTE FUNCTION audit_log_immutable();

-- 是正の状態に failed(OCS が断り、何も実行されなかった)を足す。既にあるストアにも効かせる
ALTER TABLE adjustment DROP CONSTRAINT IF EXISTS adjustment_status_check;
ALTER TABLE adjustment ADD CONSTRAINT adjustment_status_check
    CHECK (status IN ('proposed','approved','rejected','executed','reconciled','reversed','failed'));

CREATE TABLE IF NOT EXISTS idempotency_key (
    key          text NOT NULL,
    user_id      text NOT NULL,
    route        text NOT NULL,
    request_hash text NOT NULL,
    status_code  int,
    response     jsonb,
    created_at   timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (key, user_id, route)
);

-- copilot の会話。インシデントか加入者の案件に結び付く。
CREATE TABLE IF NOT EXISTS copilot_session (
    session_id   uuid PRIMARY KEY,
    user_id      text NOT NULL,
    scope_type   text NOT NULL CHECK (scope_type IN ('incident','subscriber')),
    scope_id     text NOT NULL,
    created_at   timestamptz NOT NULL DEFAULT now(),
    summary      text NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS copilot_message (
    message_id   bigserial PRIMARY KEY,
    session_id   uuid NOT NULL REFERENCES copilot_session(session_id),
    role         text NOT NULL CHECK (role IN ('user','assistant','tool')),
    content      jsonb NOT NULL,
    created_at   timestamptz NOT NULL DEFAULT now()
);

-- LLM の呼び出し1回ごとの記録(トークン数、費用、所要時間)。本文は残さない。
CREATE TABLE IF NOT EXISTS llm_call (
    call_id       bigserial PRIMARY KEY,
    at            timestamptz NOT NULL DEFAULT now(),
    trace_id      text,
    user_id       text,
    purpose       text NOT NULL,
    model         text NOT NULL,
    input_tokens  int NOT NULL DEFAULT 0,
    output_tokens int NOT NULL DEFAULT 0,
    cost_usd      numeric(10,5) NOT NULL DEFAULT 0,
    latency_ms    int NOT NULL DEFAULT 0,
    outcome       text NOT NULL
);

-- 処理の足跡。利用記録の取り込みから是正まで、同じ trace_id でつながる。
CREATE TABLE IF NOT EXISTS trace_span (
    span_id     bigserial PRIMARY KEY,
    trace_id    text NOT NULL,
    parent      text,
    name        text NOT NULL,
    started_at  timestamptz NOT NULL,
    ended_at    timestamptz,
    attrs       jsonb NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS trace_span_trace_idx ON trace_span (trace_id);

-- 分析担当の確認結果。原因の順位づけに戻す。
CREATE TABLE IF NOT EXISTS cause_feedback (
    feedback_id   bigserial PRIMARY KEY,
    incident_id   text NOT NULL,
    signature     jsonb NOT NULL,
    proposed_top  text NOT NULL,
    confirmed     text NOT NULL,
    by_user       text NOT NULL,
    at            timestamptz NOT NULL DEFAULT now()
);
-- 確定し直した・取り消したときに、前の確認に時刻を付ける。順位づけに戻すのは、付いていない(いまの)確認だけ
ALTER TABLE cause_feedback ADD COLUMN IF NOT EXISTS superseded_at timestamptz;

-- 程度側の順位表は持たない(問い合わせの時に ClickHouse の部品から作る)。前の版の表を消す。
DROP TABLE IF EXISTS ranking_entry;

-- 取り込みの進み具合。loader と detector が書く。画面の「遅れ」に使う。
CREATE TABLE IF NOT EXISTS pipeline_progress (
    component     text PRIMARY KEY,
    last_event_time timestamptz,
    last_arrived_at timestamptz,
    records       bigint NOT NULL DEFAULT 0,
    errors        bigint NOT NULL DEFAULT 0,
    updated_at    timestamptz NOT NULL DEFAULT now()
);
-- 最後にエラーを数えた時刻。updated_at と同じなら、最後の更新(検知なら最後の1回)がエラーだった
ALTER TABLE pipeline_progress ADD COLUMN IF NOT EXISTS last_error_at timestamptz;

-- 加入者の台帳(マスク済み)。racopilot.docintake が landing/subscribers.csv から書く。
-- 氏名・住所・口座番号は保管庫(vault.sql)だけにある。身分証の番号はどこにも置かない。
CREATE TABLE IF NOT EXISTS subscriber_profile (
    sub_token        text PRIMARY KEY,
    circle           text NOT NULL,
    tariff_id        text,
    status           text,
    activation_date  date,
    imsi_token       text,
    imei_token       text,
    account_token    text,
    updated_at       timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS subscriber_profile_circle_idx ON subscriber_profile (circle, tariff_id);
-- 番号は解約のあと別の人に割り当て直される(sub_token は番号から作るので、持ち主が替わっても同じ)。
-- 台帳は全件で届く。持ち主が替われば開通日が変わり(holder_since)、台帳から消えた番号は解約(deactivated_at)。
-- 是正の実行役は、補償の前に、取りすぎの時期の持ち主が今の持ち主と同じかをこれで確かめる。
ALTER TABLE subscriber_profile ADD COLUMN IF NOT EXISTS holder_since timestamptz;
ALTER TABLE subscriber_profile ADD COLUMN IF NOT EXISTS deactivated_at timestamptz;
