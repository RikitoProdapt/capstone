-- 分析用の置き場(本体: ClickHouse)。列は docs/contracts.md 5章の記録と同じ。
-- ReplacingMergeTree。並び(ORDER BY)の鍵が同じ行は、後で1件に畳まれる。読む側は FINAL を付ける。
-- 起きた時刻を持つ記録(usage、recharge、log_event)は「起きた時刻, ID」で並べる。程度側の表も調査も、時刻の範囲で
-- 引くので、ID で並べると毎回全体を読む。同じ ID は同じ記録の再送で、起きた時刻も同じなので、畳まれ方は ID だけの
-- 時と変わらない。ID で1件を引く問い合わせのために、ID に索引を付ける(下)。
-- file_event と settlement_line は ID で並べる。鍵に時刻を入れると、再送で届いた時刻が変わり、畳まれなくなる。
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
) ENGINE = ReplacingMergeTree(arrived_at) ORDER BY (start_time, record_id);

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
) ENGINE = ReplacingMergeTree(arrived_at) ORDER BY (ts, recharge_id);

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
) ENGINE = ReplacingMergeTree(arrived_at) ORDER BY (ts, event_id);

-- 時刻で並べた表を、ID やファイルで引くための索引(程度側の部品の作り直し、確定側の明細の突き合わせ)。
ALTER TABLE usage ADD INDEX IF NOT EXISTS ix_source_file source_file TYPE bloom_filter GRANULARITY 1;
ALTER TABLE usage ADD INDEX IF NOT EXISTS ix_record_id record_id TYPE bloom_filter GRANULARITY 1;
ALTER TABLE recharge ADD INDEX IF NOT EXISTS ix_recharge_id recharge_id TYPE bloom_filter GRANULARITY 1;

-- 程度側の部品: 利用記録を (1分, 軸, 軸の値, ファイル) ごとに数えたもの。racopilot.degree.parts が
-- 生の記録から作り直して置き換える(足し込みはしない)。版の大きい行が残り、is_deleted = 1 の行は FINAL で消える。
CREATE TABLE IF NOT EXISTS usage_part (
    minute       DateTime('UTC'),
    col          LowCardinality(String),
    val          String,
    source_file  String,
    records      UInt64,
    quantity     Float64,
    lag_seconds  Float64,
    arrived      DateTime64(3, 'UTC'),
    subscribers  AggregateFunction(uniq, String),
    version      UInt64,
    is_deleted   UInt8
) ENGINE = ReplacingMergeTree(version, is_deleted) ORDER BY (minute, col, val, source_file);
