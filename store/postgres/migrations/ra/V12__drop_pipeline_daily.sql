-- ライブの画面の今日の累計(V11)をやめた(2026-12-16、本人の判断で画面から外した)。使わない表と索引を外す。
-- incident の created_at の索引は残す(ライブの画面が、作られたインシデントを created_at で拾う)。
DROP TABLE pipeline_daily;
DROP INDEX alarm_created_idx;
