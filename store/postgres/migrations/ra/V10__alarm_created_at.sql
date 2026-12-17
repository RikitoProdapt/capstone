-- アラームの行を業務の DB に書いた時刻(壁の時計)。「アラーム → インシデント」を、この時刻から first_bundled_at(V9)までで測る。
-- alarm.first_detected_at は、検査がアラームに最初に足し込んだ finding の検知時刻で、finding の届く順が前後すると
-- 業務の DB の時計と並ばない(先にインシデントに入ってから、それより後の first_detected_at が付くことがある)。
-- この移行より前からある行は NULL のまま(いつ書いたか分からない。測る母集団に入れない)。
ALTER TABLE alarm ADD COLUMN created_at timestamptz;
ALTER TABLE alarm ALTER COLUMN created_at SET DEFAULT now();
