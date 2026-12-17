-- 人がインシデントを分けた記録(WORKFLOWS.md の D9)。match に合う開いたアラーム({control?, dims?})は、別のインシデントにする。
-- 検知はまとめ直しのたびに、グループから match に合うアラームを抜き出し、決まりごとに1つのグループにする。
CREATE TABLE incident_split (
    split_id    bigserial PRIMARY KEY,
    from_id     text NOT NULL,
    into_id     text NOT NULL,
    match       jsonb NOT NULL,
    split_by    text NOT NULL,
    split_at    timestamptz NOT NULL DEFAULT now(),
    reason      text NOT NULL
);
