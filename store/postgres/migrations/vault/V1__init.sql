-- 対応表の保管庫の初めの形。業務のストアとは別のデータベースに置く。
-- 当たった版は書き換えない。形を変えるときは次の版を足す(store/postgres/README.md)。
-- 平文は暗号化して持つ(AES-256-GCM。鍵は VAULT_KEY_FILE)。このデータベース単体では読めない。

CREATE TABLE token_map (
    token       text PRIMARY KEY,
    kind        text NOT NULL CHECK (kind IN ('msisdn','imsi','imei','account','cell','ne')),
    nonce       bytea NOT NULL,
    ciphertext  bytea NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now()
);

-- 加入者の KYC。身分証の番号は持たない(取り込みで捨てる)。
CREATE TABLE subscriber_kyc (
    sub_token   text PRIMARY KEY,
    nonce       bytea NOT NULL,
    ciphertext  bytea NOT NULL,       -- {name, address, account_no} を暗号化したもの
    created_at  timestamptz NOT NULL DEFAULT now()
);
