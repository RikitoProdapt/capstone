-- 苦情とインシデントの結び付き(収益保証と争いのエージェントの連絡。課題文の発展要件
-- 「確定した料金の誤りが、合う苦情を自動で更新する」)。苦情の正本は窓口の CRM にあり、ここは結び付きと状態の写し。
-- 苦情の中身は取り込んだ文書(document、kind = complaint)。complaint_id はその doc_id から 'complaint:' を除いたもの。
--
-- 原因の確定で、影響を受けた加入者の、障害が始まってからの苦情を「候補」として入れる(related は NULL)。
-- 争いのエージェントが本文を読み、この障害の苦情か(related)を決める。CRM に送るのは related が true のものだけ。
CREATE TABLE complaint_link (
    complaint_id  text NOT NULL,
    incident_id   text NOT NULL,
    sub_token     text NOT NULL,
    cause         text NOT NULL,          -- 分析担当が確定した原因
    status        text NOT NULL CHECK (status IN ('cause_confirmed', 'credited', 'withdrawn')),
    related       boolean,                -- NULL: まだ判定していない。false: 別の用件の苦情
    related_reason text,                  -- 判定の理由(一文)。人が見直すため
    judged_by     text,                   -- 判定したもの(モデルの名前、または人の ID)
    judged_at     timestamptz,
    review        text CHECK (review IN ('guard_blocked')),   -- 自動では判定できず、人が見る必要があるもの
    linked_at     timestamptz NOT NULL DEFAULT now(),
    updated_at    timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (complaint_id, incident_id)
);
CREATE INDEX complaint_link_sub_idx ON complaint_link (sub_token);
CREATE INDEX complaint_link_incident_idx ON complaint_link (incident_id);
CREATE INDEX complaint_link_pending_idx ON complaint_link (incident_id)
    WHERE related IS NULL AND review IS NULL AND status <> 'withdrawn';

-- CRM への書き戻しの送り箱。実行役(executor)が順に送り、送れたら delivered_at を付ける
CREATE TABLE crm_outbox (
    seq           bigserial PRIMARY KEY,
    complaint_id  text NOT NULL,
    payload       jsonb NOT NULL,
    created_at    timestamptz NOT NULL DEFAULT now(),
    delivered_at  timestamptz,
    attempts      int NOT NULL DEFAULT 0
);
CREATE INDEX crm_outbox_pending_idx ON crm_outbox (seq) WHERE delivered_at IS NULL;
