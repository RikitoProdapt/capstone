-- アラームが初めてインシデントに入った時刻(壁の時計)。要件「最初のアラームから 5 分以内にインシデントになる」を、
-- first_detected_at からここまでで測る。
-- incident.created_at(V8)では測れない: まとめ直しで新しい ID を取ったインシデントは、前からあったアラームを受け継ぐので、
-- 「作った時刻 − 最初のアラーム」が、検知の遅れでなく、まとめ直しまでの時間になる。
-- まとめる処理(detector の bundling、人のまとめ・分け)がどこで付けても漏れないよう、トリガで付ける。
-- 初めて付いた時だけ(インシデントの無いアラームに、インシデントが付いた時)。まとめ直しで付け替えても変えない。
ALTER TABLE alarm ADD COLUMN first_bundled_at timestamptz;

CREATE FUNCTION alarm_first_bundled() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.incident_id IS NOT NULL AND NEW.first_bundled_at IS NULL
       AND (TG_OP = 'INSERT' OR OLD.incident_id IS NULL) THEN
        NEW.first_bundled_at := now();
    END IF;
    RETURN NEW;
END $$;

CREATE TRIGGER alarm_first_bundled BEFORE INSERT OR UPDATE OF incident_id ON alarm
    FOR EACH ROW EXECUTE FUNCTION alarm_first_bundled();
-- この移行より前にインシデントに入っていたアラームは NULL のまま(いつ入ったか分からない。測る母集団に入れない)。
