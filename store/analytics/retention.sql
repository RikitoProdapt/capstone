-- 古い記録を消す決まり(TTL)。仮。事業者・法務と決める(docs/design-not-built.md 5節)。
-- 本番相当の量(利用記録 1日 約10億件)で、ディスク 2TB に収まり、調べ物に要る期間を持てる長さ。
-- これは表の作りではなく、動かす場所の運用の決まり。ANALYTICS_RETENTION=on のときだけ、表の作り(clickhouse.sql)の後に
-- 当てる(racopilot.analytics.clickhouse_store)。日付の決まった記録(過去14日のデータセット、テスト)を入れる場所で
-- 当てると、入れた途端に消える。
-- 生の記録は 14 日(起きた時刻から)。1つ1つの記録までさかのぼる調べ物は、見つけてから数日のうちに行うので足りる。
-- 生の記録が消えた後も残るもの:
-- - finding と精算の行は 1 年(何が起き、いくら漏れ、どう決着したかを、監査・精算の争いに使う)。
-- - 程度側のキャッシュ(usage_bucket)は 8 週。作り直しは生の記録がある区切りだけを置き換えるので、14 日より古い区切りも
--   消えずに残り、過去の同じ曜日・時刻との比べに使える。
ALTER TABLE usage MODIFY TTL toDateTime(start_time) + INTERVAL 14 DAY;
ALTER TABLE recharge MODIFY TTL toDateTime(ts) + INTERVAL 14 DAY;
ALTER TABLE log_event MODIFY TTL toDateTime(ts) + INTERVAL 14 DAY;
ALTER TABLE file_event MODIFY TTL toDateTime(arrived_at) + INTERVAL 14 DAY;
ALTER TABLE finding MODIFY TTL toDateTime(event_time) + INTERVAL 365 DAY;
ALTER TABLE settlement_line MODIFY TTL toDateTime(arrived_at) + INTERVAL 365 DAY;
ALTER TABLE usage_bucket MODIFY TTL bucket + INTERVAL 56 DAY;
