-- インシデントの行を作った時刻(壁の時計)。opened_at は「最初のアラームを検知した時刻」で、行を作った時刻ではない。
-- 要件「最初のアラームから 5 分以内にインシデントになる」を、alarm.first_detected_at から created_at までで測る。
-- この移行より前からある行は、移行した時刻になる(測る母集団から外すこと)。
ALTER TABLE incident ADD COLUMN created_at timestamptz NOT NULL DEFAULT now();
