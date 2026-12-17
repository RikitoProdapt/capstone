-- 日ごと(UTC の日)の件数。loader が、ストアに入れるのと同じ取引で足す。ライブの画面の今日の累計(GET /live/stream の
-- summary.totals)に使い、誰が開いても、API を起こし直しても同じ数を出す。
-- item: files(ファイルの終わりの印 TRAILER)、rows(そのファイルの読んだ行。はじいた行を含む)、findings(新しく開いた検知)。
-- 落ちて同じバッチを読み直すと、同じ件数がもう一度足される(pipeline_progress と同じ)。
CREATE TABLE pipeline_daily (
    day   date   NOT NULL,
    item  text   NOT NULL,
    n     bigint NOT NULL DEFAULT 0,
    PRIMARY KEY (day, item)
);
-- 今日作られたアラームとインシデントを数える(V8、V10 の created_at)
CREATE INDEX alarm_created_idx ON alarm (created_at);
CREATE INDEX incident_created_idx ON incident (created_at);
