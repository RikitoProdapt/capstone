-- 番号の割り当て直し(コミット 1e6d536)。番号は解約のあと別の人に割り当て直される(sub_token は番号から作るので、
-- 持ち主が替わっても同じ)。是正の実行役は、補償の前に、取りすぎの時期の持ち主が今の持ち主と同じかを確かめる。

-- 台帳は全件で届く。持ち主が替われば開通日が変わり(holder_since)、台帳から消えた番号は解約(deactivated_at)。
ALTER TABLE subscriber_profile ADD COLUMN holder_since timestamptz;
ALTER TABLE subscriber_profile ADD COLUMN deactivated_at timestamptz;

-- 最初に取りすぎた記録の時刻(一括の補償で、検査の結果から)。是正の実行役が、その時期の持ち主と今の持ち主を比べる。
ALTER TABLE adjustment_item ADD COLUMN charged_from timestamptz;
-- held: 送らずに人に回した(解約済み、持ち主が替わった、台帳に無い)。理由は held_reason
ALTER TABLE adjustment_item ADD COLUMN held_reason text;
ALTER TABLE adjustment_item DROP CONSTRAINT adjustment_item_state_check;
ALTER TABLE adjustment_item ADD CONSTRAINT adjustment_item_state_check
    CHECK (state IN ('pending','done','failed','reversed','held'));
