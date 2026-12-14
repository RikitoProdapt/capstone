-- 分析用の置き場(この PC 用の代役: DuckDB)。列は docs/contracts.md 5章の記録と同じ。
-- 主キーで重複を除く(同じ記録が2回届いても1件)。時刻は UTC(タイムゾーンなしの TIMESTAMP)。
-- dims と detail と attrs は JSON の文字列。finding は dims の中身を列にも展開して持つ。

CREATE TABLE IF NOT EXISTS usage (
    record_id     VARCHAR PRIMARY KEY,
    sub_token     VARCHAR,
    imsi_token    VARCHAR,
    imei_token    VARCHAR,
    circle        VARCHAR,
    service       VARCHAR,
    rating_group  VARCHAR,
    unit          VARCHAR,
    start_time    TIMESTAMP,
    quantity      DOUBLE,
    cell_token    VARCHAR,
    cell_cluster  VARCHAR,
    tariff_id     VARCHAR,
    rated_amount  DECIMAL(16,2),
    partner_id    VARCHAR,
    ne_token      VARCHAR,
    source_file   VARCHAR,
    file_seq      BIGINT,
    line_no       BIGINT,
    format        VARCHAR,
    arrived_at    TIMESTAMP
);
CREATE INDEX IF NOT EXISTS usage_start_idx ON usage (start_time);
CREATE INDEX IF NOT EXISTS usage_sub_idx ON usage (sub_token);

CREATE TABLE IF NOT EXISTS recharge (
    recharge_id     VARCHAR PRIMARY KEY,
    sub_token       VARCHAR,
    circle          VARCHAR,
    channel         VARCHAR,
    amount          DECIMAL(16,2),
    balance_before  DECIMAL(16,2),
    balance_after   DECIMAL(16,2),
    ts              TIMESTAMP,
    arrived_at      TIMESTAMP
);
CREATE INDEX IF NOT EXISTS recharge_sub_idx ON recharge (sub_token);

CREATE TABLE IF NOT EXISTS finding (
    finding_id    VARCHAR PRIMARY KEY,
    control       VARCHAR,
    ref_type      VARCHAR,
    ref_id        VARCHAR,
    sub_token     VARCHAR,
    dims          VARCHAR,
    service       VARCHAR,
    rating_group  VARCHAR,
    tariff_id     VARCHAR,
    ne_token      VARCHAR,
    circle        VARCHAR,
    cell_cluster  VARCHAR,
    partner_id    VARCHAR,
    source_file   VARCHAR,
    event_time    TIMESTAMP,
    expected      DOUBLE,
    actual        DOUBLE,
    delta         DECIMAL(16,2),
    detail        VARCHAR,
    detected_at   TIMESTAMP,
    status        VARCHAR,                   -- detail.status(open / revised / resolved)。同じ finding_id は後の値が勝つ
    version       BIGINT                     -- 後先を決める数。detected_at(ミリ秒)× 4 + 状態の順(open 0, revised 1, resolved 2)
);
ALTER TABLE finding ADD COLUMN IF NOT EXISTS status VARCHAR;
ALTER TABLE finding ADD COLUMN IF NOT EXISTS version BIGINT;
CREATE INDEX IF NOT EXISTS finding_time_idx ON finding (event_time);
CREATE INDEX IF NOT EXISTS finding_sub_idx ON finding (sub_token);

CREATE TABLE IF NOT EXISTS file_event (
    event_id        VARCHAR PRIMARY KEY,     -- source_file + kind
    source_file     VARCHAR,
    stream          VARCHAR,
    ne_token        VARCHAR,
    partner_id      VARCHAR,
    file_seq        BIGINT,
    kind            VARCHAR,
    declared_count  BIGINT,
    arrived_count   BIGINT,
    arrived_at      TIMESTAMP
);

CREATE TABLE IF NOT EXISTS settlement_line (
    line_id         VARCHAR PRIMARY KEY,     -- source_file + service + rating_group
    partner_id      VARCHAR,
    usage_date      DATE,
    service         VARCHAR,
    rating_group    VARCHAR,
    record_count    BIGINT,
    settled_amount  DECIMAL(16,2),
    source_file     VARCHAR,
    arrived_at      TIMESTAMP
);

CREATE TABLE IF NOT EXISTS log_event (
    event_id    VARCHAR PRIMARY KEY,         -- ne_token + ts + event + 中身のハッシュ
    ts          TIMESTAMP,
    ne_token    VARCHAR,
    net_token   VARCHAR,
    level       VARCHAR,
    component   VARCHAR,
    event       VARCHAR,
    attrs       VARCHAR,
    message     VARCHAR,
    arrived_at  TIMESTAMP
);
CREATE INDEX IF NOT EXISTS log_event_ts_idx ON log_event (ts);
