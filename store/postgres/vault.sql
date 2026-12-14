-- 対応表の保管庫。業務の置き場とは別のデータベースに置く。
-- 平文は暗号化して持つ(AES-256-GCM。鍵は VAULT_KEY_FILE)。このデータベース単体では読めない。

CREATE TABLE IF NOT EXISTS token_map (
    token       text PRIMARY KEY,
    kind        text NOT NULL CHECK (kind IN ('msisdn','imsi','imei','account','cell','ne')),
    nonce       bytea NOT NULL,
    ciphertext  bytea NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now()
);

-- 加入者の KYC。身分証の番号は持たない(取り込みで捨てる)。
CREATE TABLE IF NOT EXISTS subscriber_kyc (
    sub_token   text PRIMARY KEY,
    nonce       bytea NOT NULL,
    ciphertext  bytea NOT NULL,       -- {name, address, account_no} を暗号化したもの
    created_at  timestamptz NOT NULL DEFAULT now()
);
