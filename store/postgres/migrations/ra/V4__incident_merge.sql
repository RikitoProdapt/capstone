-- 人がインシデントをまとめた記録(WORKFLOWS.md の D9)。検知はまとめ直しのたびに、まとめ先(into_id)のアラームを含む
-- グループを1つにつなぐ(人の判断を、次の作り直しで分け直さない)。
CREATE TABLE incident_merge (
    from_id    text PRIMARY KEY,
    into_id    text NOT NULL,
    merged_by  text NOT NULL,
    merged_at  timestamptz NOT NULL DEFAULT now(),
    reason     text NOT NULL
);
CREATE INDEX incident_merge_into_idx ON incident_merge (into_id);
