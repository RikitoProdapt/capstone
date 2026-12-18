-- 分析用のストア(本体: ClickHouse)。列は docs/reference/contracts.md 5章の記録と同じ。
-- ReplacingMergeTree。並び(ORDER BY)のキーが同じ行は、後で1件に畳まれる。読む側は FINAL を付ける。
-- 起きた時刻を持つ記録(usage、recharge、log_event)は「起きた時刻, ID」で並べる。程度側の表も調査も、時刻の範囲で
-- 引くので、ID で並べると毎回全体を読む。同じ ID は同じ記録の再送で、起きた時刻も同じなので、畳まれ方は ID だけの
-- 時と変わらない。
-- file_event と settlement_line は ID で並べる。キーに時刻を入れると、再送で届いた時刻が変わり、畳まれなくなる。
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
    arrived_at    DateTime64(3, 'UTC'),
    loaded_at     DateTime64(3, 'UTC') DEFAULT now64(3, 'UTC')    -- ストアに入った時刻(程度側のキャッシュのリフレッシュが使う)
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
    created_at      Nullable(DateTime64(3, 'UTC')),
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

-- 程度側のキャッシュのリフレッシュが、前回より後に入った行だけを読むための索引。
ALTER TABLE usage ADD INDEX IF NOT EXISTS ix_loaded_at loaded_at TYPE minmax GRANULARITY 1;

-- 加入者ごとの明細(Bills の画面、請求の説明)を引くための索引。表は時刻の順に並んでいるので、索引が無いと
-- 1 人分を引くのに表を全部読む(2026-12-17 VM、利用 2.1 億行で 100 秒を超えた)。誤って当たる割合は 0.1%:
-- 1% では無関係な区切りが 1% 当たり、FINAL が前後を読み足して 880 万行を読んでいた。
ALTER TABLE usage ADD INDEX IF NOT EXISTS ix_subscriber sub_token TYPE bloom_filter(0.001) GRANULARITY 1;
ALTER TABLE recharge ADD INDEX IF NOT EXISTS ix_subscriber sub_token TYPE bloom_filter(0.001) GRANULARITY 1;
ALTER TABLE finding ADD INDEX IF NOT EXISTS ix_subscriber sub_token TYPE bloom_filter(0.001) GRANULARITY 1;

-- 古い記録を消す決まり(TTL)は、ここでなく retention.sql にある(動かす場所が有効にしたときだけ当てる)。

-- 程度側のキャッシュ: 利用記録を (起きた時刻の区切り, 届いた時刻の区切り, 軸, 軸の値) ごとに数えたもの。
-- racopilot.degree.cache が、区切りごとに生の記録から数え直して置き換える(足し込みはしない)。
-- 版の大きい行が残り、is_deleted = 1 の行は FINAL で消える。区切りの幅は racopilot.degree.cache.BUCKET_SECONDS。
CREATE TABLE IF NOT EXISTS usage_bucket (
    bucket          DateTime('UTC'),
    arrived_bucket  DateTime('UTC'),
    col             LowCardinality(String),
    val             String,
    records         UInt64,
    quantity        Float64,
    lag_seconds     Float64,
    subscribers     AggregateFunction(uniqHLL12, String),   -- 数え方は racopilot.degree.cache.SUBSCRIBERS
    version         UInt64,
    is_deleted      UInt8
) ENGINE = ReplacingMergeTree(version, is_deleted) ORDER BY (bucket, col, val, arrived_bucket);

-- 程度側のキャッシュのリフレッシュが、どこまで見たか(ストアに入った時刻)。
CREATE TABLE IF NOT EXISTS degree_mark (
    name  String,
    at    DateTime64(3, 'UTC')
) ENGINE = ReplacingMergeTree(at) ORDER BY name;
