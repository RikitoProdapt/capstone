-- 分析用の置き場(本体: ClickHouse)。列は docs/contracts.md 5章の記録と同じ。
-- 【未検証】この PC には ClickHouse が無いので、この DDL は一度も流していない。
-- ReplacingMergeTree を ID で並べる。同じ ID の行は後で1件に畳まれる。読む側は FINAL を付ける。
-- finding は同じ finding_id で出し直される(open → revised → resolved)。version の大きい行が残る。
-- 文は「;」で区切る。racopilot.analytics.clickhouse_store が1文ずつ流す。

CREATE TABLE IF NOT EXISTS usage (
    record_id     String,
    sub_token     Nullable(String),
    imsi_token    Nullable(String),
    imei_token    Nullable(String),
    circle        Nullable(String),
    service       Nullable(String),
    rating_group  Nullable(String),
    unit          Nullable(String),
    start_time    DateTime64(3, 'UTC'),
    quantity      Float64,
    cell_token    Nullable(String),
    cell_cluster  Nullable(String),
    tariff_id     Nullable(String),
    rated_amount  Nullable(Decimal(16,2)),
    partner_id    Nullable(String),
    ne_token      Nullable(String),
    source_file   Nullable(String),
    file_seq      Nullable(Int64),
    line_no       Nullable(Int64),
    format        Nullable(String),
    arrived_at    DateTime64(3, 'UTC')
) ENGINE = ReplacingMergeTree(arrived_at) ORDER BY record_id;

CREATE TABLE IF NOT EXISTS recharge (
    recharge_id     String,
    sub_token       Nullable(String),
    circle          Nullable(String),
    channel         Nullable(String),
    amount          Nullable(Decimal(16,2)),
    balance_before  Nullable(Decimal(16,2)),
    balance_after   Nullable(Decimal(16,2)),
    ts              DateTime64(3, 'UTC'),
    arrived_at      DateTime64(3, 'UTC')
) ENGINE = ReplacingMergeTree(arrived_at) ORDER BY recharge_id;

CREATE TABLE IF NOT EXISTS finding (
    finding_id    String,
    control       String,
    ref_type      Nullable(String),
    ref_id        Nullable(String),
    sub_token     Nullable(String),
    dims          String,
    service       Nullable(String),
    rating_group  Nullable(String),
    tariff_id     Nullable(String),
    ne_token      Nullable(String),
    circle        Nullable(String),
    cell_cluster  Nullable(String),
    partner_id    Nullable(String),
    source_file   Nullable(String),
    event_time    DateTime64(3, 'UTC'),
    expected      Nullable(Float64),
    actual        Nullable(Float64),
    delta         Nullable(Decimal(16,2)),
    detail        String,
    detected_at   DateTime64(3, 'UTC'),
    status        Nullable(String),
    version       Int64
) ENGINE = ReplacingMergeTree(version) ORDER BY finding_id;

CREATE TABLE IF NOT EXISTS file_event (
    event_id        String,
    source_file     String,
    stream          Nullable(String),
    ne_token        Nullable(String),
    partner_id      Nullable(String),
    file_seq        Nullable(Int64),
    kind            String,
    declared_count  Nullable(Int64),
    arrived_count   Nullable(Int64),
    arrived_at      DateTime64(3, 'UTC')
) ENGINE = ReplacingMergeTree(arrived_at) ORDER BY event_id;

CREATE TABLE IF NOT EXISTS settlement_line (
    line_id         String,
    partner_id      Nullable(String),
    usage_date      Nullable(Date),
    service         Nullable(String),
    rating_group    Nullable(String),
    record_count    Nullable(Int64),
    settled_amount  Nullable(Decimal(16,2)),
    source_file     Nullable(String),
    arrived_at      DateTime64(3, 'UTC')
) ENGINE = ReplacingMergeTree(arrived_at) ORDER BY line_id;

CREATE TABLE IF NOT EXISTS log_event (
    event_id    String,
    ts          DateTime64(3, 'UTC'),
    ne_token    Nullable(String),
    net_token   Nullable(String),
    level       Nullable(String),
    component   Nullable(String),
    event       Nullable(String),
    attrs       String,
    message     Nullable(String),
    arrived_at  DateTime64(3, 'UTC')
) ENGINE = ReplacingMergeTree(arrived_at) ORDER BY event_id;
