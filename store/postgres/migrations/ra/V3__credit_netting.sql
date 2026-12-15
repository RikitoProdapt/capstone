-- 単発と一括の補償の重なり(WORKFLOWS.md の B3)。一括の補償は、その加入者に既に払う(承認済み以降の)単発の補償を
-- 1人あたりの額から差し引く。差し引いた額を対象ごとに残す(お客様対応が説明できるように)。
ALTER TABLE adjustment_item ADD COLUMN netted numeric(12,2) NOT NULL DEFAULT 0;
