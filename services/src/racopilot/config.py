"""設定。すべて環境変数から読む。鍵はファイルで渡す(docs/contracts.md 2章)。
外部のサービスの鍵(OpenAI の API キー)は、Azure の Key Vault から読む(`KEY_VAULT_URL`。VM のマネージド ID で入る)。"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from pathlib import Path


def _env(name: str, default: str | None = None) -> str | None:
    value = os.environ.get(name)
    return value if value not in (None, "") else default


def _secret_file(name: str) -> str | None:
    """`NAME_FILE` が指すファイルの中身(コンテナの secrets)。無ければ None。値はログに出さない。"""
    path = _env(name + "_FILE")
    if not path:
        return None
    text = Path(path).read_text(encoding="utf-8").strip()
    return text or None


def _key_vault_secret(name: str) -> str | None:
    """`KEY_VAULT_URL` の Key Vault にある秘密 `name`。Key Vault が設定されていなければ None。
    読めなければ None にして、理由の種類だけをログに出す(値は出さない)。"""
    url = _env("KEY_VAULT_URL")
    if not url:
        return None
    try:
        from azure.identity import DefaultAzureCredential
        from azure.keyvault.secrets import SecretClient
        return SecretClient(url, DefaultAzureCredential()).get_secret(name).value or None
    except Exception as exc:  # noqa: BLE001 鍵が無くても、ほかの機能は動かす(copilot は縮退モード)
        logging.getLogger(__name__).warning("Key Vault から %s を読めなかった: %s", name, type(exc).__name__)
        return None


def _pg_dsn(prefix: str, default_name: str) -> str | None:
    """`{prefix}_DSN` があればそれ。無ければ `{prefix}_HOST` と `{prefix}_PASSWORD_FILE` から組み立てる。

    コンテナでは後者を使う(パスワードを環境変数に置かないため)。
    """
    dsn = _env(prefix + "_DSN")
    if dsn:
        return dsn
    host = _env(prefix + "_HOST")
    if not host:
        return None
    from urllib.parse import quote

    user = _env(prefix + "_USER", default_name)
    name = _env(prefix + "_DB", default_name)
    port = _env(prefix + "_PORT", "5432")
    password = _secret_file(prefix + "_PASSWORD") or ""
    return f"postgresql://{quote(user)}:{quote(password, safe='')}@{host}:{port}/{name}"


def read_key(path: str | None, purpose: str) -> bytes:
    """鍵ファイルを読む。無いときは、どの鍵が無いかだけを言う(値は出さない)。"""
    if not path:
        raise RuntimeError(f"{purpose} の鍵ファイルが設定されていない")
    data = Path(path).read_bytes().strip()
    if len(data) < 16:
        raise RuntimeError(f"{purpose} の鍵が短すぎる")
    return data


@dataclass(frozen=True)
class Settings:
    kafka_bootstrap: str
    pg_dsn: str
    vault_pg_dsn: str | None
    analytics_url: str
    qdrant_url: str
    mask_key_file: str | None      # clear zone だけが持つ
    vault_key_file: str | None     # vault だけが持つ
    jwt_key_file: str | None
    landing_dir: str
    ref_dir: str
    openai_api_key: str | None                   # 無ければ copilot は縮退モード
    ocs_url: str
    vault_url: str | None = None                 # 公開 API が保管庫のサービスを呼ぶ先(設定されていれば、API は保管庫を直接開かない)
    vault_service_token_file: str | None = None  # 保管庫のサービス用の資格情報のファイル
    # クイックログイン(利用者を選ぶだけで入る口)の、全員共通の合言葉。無ければクイックログインは閉じる
    demo_passphrase: str | None = None

    @staticmethod
    def from_env() -> "Settings":
        return Settings(
            kafka_bootstrap=_env("KAFKA_BOOTSTRAP", "localhost:9092"),
            pg_dsn=_pg_dsn("PG", "ra") or "",
            vault_pg_dsn=_pg_dsn("VAULT_PG", "vault"),
            analytics_url=_env("ANALYTICS_URL") or "",
            qdrant_url=_env("QDRANT_URL") or "",
            mask_key_file=_env("MASK_KEY_FILE"),
            vault_key_file=_env("VAULT_KEY_FILE"),
            jwt_key_file=_env("JWT_KEY_FILE"),
            landing_dir=_env("LANDING_DIR", "data/landing"),
            ref_dir=_env("REF_DIR", "data/landing/ref"),
            openai_api_key=_env("OPENAI_API_KEY") or _key_vault_secret("openai-api-key"),
            ocs_url=_env("OCS_URL", "http://localhost:8090"),
            vault_url=_env("VAULT_URL"),
            vault_service_token_file=_env("VAULT_SERVICE_TOKEN_FILE"),
            demo_passphrase=_secret_file("DEMO_PASSPHRASE"),
        )
