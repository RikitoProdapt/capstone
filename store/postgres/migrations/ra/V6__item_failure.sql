-- 対象ごとの失敗の理由(WORKFLOWS.md の P4)。承認者が、やり直すか取り消すかを理由を見て決める。
-- failure_reason: not_in_vault(保管庫で番号に戻せない)| ocs_not_found | ocs_conflict | ocs_rejected | ocs_refused | no_credit_ref
-- failure_http_status: OCS が断ったときの HTTP の状態(OCS の本文は残さない。番号が書き返されうる)
ALTER TABLE adjustment_item ADD COLUMN failure_reason text;
ALTER TABLE adjustment_item ADD COLUMN failure_http_status int;
