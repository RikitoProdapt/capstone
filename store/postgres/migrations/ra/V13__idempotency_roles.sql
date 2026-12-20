-- 冪等キーに、応答を作ったときの役割を残す。役割が変わった後に、前の応答(役割を外された中身を含みうる)を返さないため。
ALTER TABLE idempotency_key ADD COLUMN roles text[];
