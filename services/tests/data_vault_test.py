"""保管庫の試験。本物の PostgreSQL(pgserver)に置き、データベースに平文が無いことまで確かめる。"""
from __future__ import annotations

import psycopg
import pytest
from fastapi.testclient import TestClient

from racopilot.masking import Masker
from racopilot.vault import Vault
from racopilot.vault.app import create_app
from racopilot.vault.store import derive_key

KEY = derive_key(b"vault-test-key-material-000000")
MASK_KEY = b"test-key-not-for-production"
SERVICE = "svc-credential-for-tests-0001"


@pytest.fixture
def vault(vault_dsn) -> Vault:
    return Vault(vault_dsn, KEY, Masker(MASK_KEY, {"9820": "CIRCLE07"}))


def dump(dsn: str) -> bytes:
    out = b""
    with psycopg.connect(dsn) as conn:
        for table in ("token_map", "subscriber_kyc"):
            for row in conn.execute(f"SELECT * FROM {table}"):
                out += b"|".join(bytes(v) if isinstance(v, (bytes, memoryview)) else str(v).encode() for v in row)
    return out


def test_round_trip_and_no_clear_text_at_rest(vault: Vault, vault_dsn: str):
    token = vault.register("msisdn", "+91 98200 12345")
    assert token == "98XX-CIRCLE07-SUB_I4LO4P5GFFQE"
    assert vault.register("msisdn", "9820012345") == token            # 2回目は何もしない
    imsi = vault.register("imsi", "404200123456789")
    acc = vault.register("account", "ACCT-0099-XYZ")
    vault.put_kyc(token, {"name": "Rahul Sharma", "address": "12 MG Road, Mumbai", "account_no": "ACCT-0099-XYZ",
                          "id_doc_no": "1234 5678 9012"})

    assert vault.unmask(token) == {"token": token, "kind": "msisdn", "clear": "9820012345", "value": "9820012345"}
    assert vault.msisdns([token, imsi, "nope"]) == {token: "9820012345"}
    assert vault.unmask(imsi)["clear"] == "404200123456789"
    assert vault.unmask(acc)["clear"] == "ACCT-0099-XYZ"
    assert vault.unmask("NE_DOESNOTEXIST") is None
    kyc = vault.get_kyc(token)
    assert kyc == {"name": "Rahul Sharma", "address": "12 MG Road, Mumbai", "account_no": "ACCT-0099-XYZ"}

    raw = dump(vault_dsn)
    for clear in (b"9820012345", b"404200123456789", b"ACCT-0099-XYZ", b"Rahul", b"Sharma", b"MG Road",
                  b"1234 5678 9012", b"123456789012"):
        assert clear not in raw
    with psycopg.connect(vault_dsn) as conn:
        assert conn.execute("SELECT count(*) FROM token_map").fetchone()[0] == 3


def test_wrong_key_and_moved_ciphertext_fail(vault: Vault, vault_dsn: str):
    a = vault.register("msisdn", "9820012345")
    b = vault.register("msisdn", "9820054321")
    other = Vault(vault_dsn, derive_key(b"another-key-material-11111111"))
    with pytest.raises(RuntimeError) as err:
        other.unmask(a)
    assert "9820012345" not in str(err.value)
    # 暗号文を別のトークンの行に付け替えると、復号に失敗する
    with psycopg.connect(vault_dsn) as conn:
        conn.execute("UPDATE token_map t SET nonce = s.nonce, ciphertext = s.ciphertext FROM token_map s "
                     "WHERE t.token = %s AND s.token = %s", (a, b))
    with pytest.raises(RuntimeError):
        vault.unmask(a)
    assert vault.unmask(b)["clear"] == "9820054321"


def test_http_requires_service_credential(vault: Vault):
    token = vault.register("msisdn", "9820012345")
    vault.put_kyc(token, {"name": "Rahul Sharma", "address": "x", "account_no": "y"})
    client = TestClient(create_app(vault, SERVICE))
    assert client.post("/unmask", json={"token": token}).status_code == 401
    assert client.post("/unmask", json={"token": token}, headers={"Authorization": "Bearer wrong"}).status_code == 401
    ok = client.post("/unmask", json={"token": token, "include_kyc": True},
                     headers={"Authorization": f"Bearer {SERVICE}"})
    assert ok.status_code == 200 and ok.json()["clear"] == "9820012345" and ok.json()["kyc"]["name"] == "Rahul Sharma"
    headers = {"Authorization": f"Bearer {SERVICE}"}
    assert client.post("/unmask", json={"token": "NE_NOPE"}, headers=headers).status_code == 404
    assert client.post("/unmask", json={"token": "x'; DROP TABLE token_map;--"}, headers=headers).status_code == 422


def test_kyc_for_many_subscribers_in_one_read(vault_dsn):
    vault = Vault(vault_dsn, KEY, Masker(MASK_KEY, {"9820": "CIRCLE07"}))
    first, second = vault.register("msisdn", "9820012345"), vault.register("msisdn", "9820054321")
    vault.put_kyc(first, {"name": "Rahul Sharma", "address": "12 MG Road, Mumbai", "account_no": "ACCT-0099-XYZ"})
    vault.put_kyc(second, {"name": "Asha Rao", "address": "4 Park St", "account_no": "ACCT-1"})
    many = vault.get_kyc_many([first, second, first, "98XX-CIRCLE01-SUB_NOTTHERE", ""])
    assert set(many) == {first, second} and many[first] == vault.get_kyc(first)
    assert many[second]["name"] == "Asha Rao" and vault.get_kyc_many([]) == {}

