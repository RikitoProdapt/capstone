"""保管庫の本体(clear zone)。

- 平文は AES-256-GCM で暗号化して置く。鍵は `VAULT_KEY_FILE` から導く。データベース単体では読めない。
- 追加の認証データ(AAD)にトークンと種類を入れる。暗号文を別のトークンの行に付け替えると復号に失敗する。
- ログと例外の文に平文を入れない。
"""
from __future__ import annotations

import json
import os
from typing import Any

import psycopg
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from ..config import read_key
from ..masking import Masker

KINDS = ("msisdn", "imsi", "imei", "account", "cell", "ne")


def load_vault_key(path: str | None) -> bytes:
    """鍵ファイルの中身から 256 ビットの鍵を導く(HKDF-SHA256)。"""
    material = read_key(path, "保管庫")
    return derive_key(material)


def derive_key(material: bytes) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=b"racopilot-vault-v1").derive(material)


class Vault:
    def __init__(self, dsn: str, key: bytes, masker: Masker | None = None):
        if len(key) != 32:
            raise ValueError("保管庫の鍵は 32 バイト")
        self._dsn = dsn
        self._aead = AESGCM(key)
        self._masker = masker

    # --- 暗号 ---
    def _seal(self, aad: str, clear: str) -> tuple[bytes, bytes]:
        nonce = os.urandom(12)
        return nonce, self._aead.encrypt(nonce, clear.encode("utf-8"), aad.encode("utf-8"))

    def _open(self, aad: str, nonce: bytes, ciphertext: bytes) -> str:
        try:
            return self._aead.decrypt(bytes(nonce), bytes(ciphertext), aad.encode("utf-8")).decode("utf-8")
        except InvalidTag:
            raise RuntimeError("保管庫の行を復号できない(鍵が違うか、行が書き換えられている)") from None

    # --- トークン ---
    def token_for(self, kind: str, clear: str) -> str | None:
        """マスクの規則でトークンを作る(masker を渡してあるときだけ)。"""
        if self._masker is None:
            raise RuntimeError("masker が無いのでトークンを作れない")
        m = self._masker
        return {"msisdn": m.msisdn, "imsi": m.imsi, "imei": m.imei, "account": m.account,
                "cell": m.cell, "ne": m.host}[kind](clear)

    def register(self, kind: str, clear: str, token: str | None = None) -> str | None:
        """平文を登録し、トークンを返す。既にあれば何もしない。docintake が使う。"""
        return self.register_many([(kind, clear, token)])[0]

    def register_many(self, items: list[tuple[str, str, str | None]]) -> list[str | None]:
        tokens: list[str | None] = []
        rows = []
        for kind, clear, token in items:
            if kind not in KINDS:
                raise ValueError("知らない種類")
            token = token or self.token_for(kind, clear)
            tokens.append(token)
            if token is None:
                continue
            if kind == "msisdn":
                clear = Masker.normalise_msisdn(clear) or clear
            nonce, ciphertext = self._seal(f"{kind}|{token}", clear)
            rows.append((token, kind, nonce, ciphertext))
        if rows:
            with psycopg.connect(self._dsn) as conn, conn.cursor() as cur:
                # まとめて入れる: COPY で一時表に流し込み、1 回の INSERT で重複を除く(1行ずつの INSERT は件数の分だけ遅い)
                cur.execute("CREATE TEMP TABLE tm_in (token text, kind text, nonce bytea, ciphertext bytea) ON COMMIT DROP")
                with cur.copy("COPY tm_in (token, kind, nonce, ciphertext) FROM STDIN") as cp:
                    for r in rows:
                        cp.write_row(r)
                cur.execute("INSERT INTO token_map (token, kind, nonce, ciphertext) "
                            "SELECT DISTINCT ON (token) token, kind, nonce, ciphertext FROM tm_in "
                            "ON CONFLICT (token) DO NOTHING")
        return tokens

    def unmask(self, token: str) -> dict[str, str] | None:
        """トークンを平文に戻す。無ければ None。呼ぶ側(API)が権限の確認と監査を済ませていること。"""
        with psycopg.connect(self._dsn) as conn:
            row = conn.execute("SELECT kind, nonce, ciphertext FROM token_map WHERE token = %s", (token,)).fetchone()
        if row is None:
            return None
        kind, nonce, ciphertext = row
        clear = self._open(f"{kind}|{token}", nonce, ciphertext)
        return {"token": token, "kind": kind, "clear": clear, "value": clear}   # value は api.ports.VaultPort の名前

    def msisdns(self, sub_tokens: list[str]) -> dict[str, str]:
        """sub_token -> 平文の MSISDN。executor(clear zone)が補償を OCS に送るときに使う。"""
        if not sub_tokens:
            return {}
        with psycopg.connect(self._dsn) as conn:
            rows = conn.execute("SELECT token, nonce, ciphertext FROM token_map WHERE kind = 'msisdn' "
                                "AND token = ANY(%s)", (list(sub_tokens),)).fetchall()
        return {token: self._open(f"msisdn|{token}", nonce, ciphertext) for token, nonce, ciphertext in rows}

    # --- KYC ---
    def put_kyc(self, sub_token: str, kyc: dict[str, Any]) -> None:
        self.put_kyc_many([(sub_token, kyc)])

    def put_kyc_many(self, items: list[tuple[str, dict[str, Any]]]) -> None:
        """{name, address, account_no} を暗号化して置く。身分証の番号は受け取っても捨てる。"""
        rows = []
        for sub_token, kyc in items:
            kept = {k: kyc.get(k) for k in ("name", "address", "account_no")}
            nonce, ciphertext = self._seal(f"kyc|{sub_token}", json.dumps(kept, ensure_ascii=False, sort_keys=True))
            rows.append((sub_token, nonce, ciphertext))
        if rows:
            with psycopg.connect(self._dsn) as conn, conn.cursor() as cur:
                cur.execute("CREATE TEMP TABLE kyc_in (sub_token text, nonce bytea, ciphertext bytea) ON COMMIT DROP")
                with cur.copy("COPY kyc_in (sub_token, nonce, ciphertext) FROM STDIN") as cp:
                    for r in rows:
                        cp.write_row(r)
                # 同じ加入者が1回のまとまりに2度あれば、後の行が勝つ(1行ずつ入れていた時と同じ)
                cur.execute("INSERT INTO subscriber_kyc (sub_token, nonce, ciphertext) "
                            "SELECT DISTINCT ON (sub_token) sub_token, nonce, ciphertext FROM "
                            "(SELECT *, row_number() OVER () AS n FROM kyc_in) t ORDER BY sub_token, n DESC "
                            "ON CONFLICT (sub_token) DO UPDATE SET nonce = EXCLUDED.nonce, ciphertext = EXCLUDED.ciphertext")

    def get_kyc(self, sub_token: str) -> dict[str, Any] | None:
        return self.get_kyc_many([sub_token]).get(sub_token)

    def get_kyc_many(self, sub_tokens: list[str]) -> dict[str, dict[str, Any]]:
        """sub_token -> KYC。無いものは返さない。まとめて1回で読む(1件ずつ接続を開くと、件数の分だけ遅い)。"""
        wanted = sorted({t for t in sub_tokens if t})
        if not wanted:
            return {}
        with psycopg.connect(self._dsn) as conn:
            rows = conn.execute("SELECT sub_token, nonce, ciphertext FROM subscriber_kyc WHERE sub_token = ANY(%s)",
                                (wanted,)).fetchall()
        return {token: json.loads(self._open(f"kyc|{token}", nonce, ciphertext)) for token, nonce, ciphertext in rows}
