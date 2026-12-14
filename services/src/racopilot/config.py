"""設定。すべて環境変数から読む。鍵はファイルで渡す(docs/contracts.md 2章)。"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _env(name: str, default: str | None = None) -> str | None:
    value = os.environ.get(name)
    return value if value not in (None, "") else default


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
    anthropic_api_key: str | None
    ocs_url: str

    @staticmethod
    def from_env() -> "Settings":
        return Settings(
            kafka_bootstrap=_env("KAFKA_BOOTSTRAP", "localhost:9092"),
            pg_dsn=_env("PG_DSN", ""),
            vault_pg_dsn=_env("VAULT_PG_DSN"),
            analytics_url=_env("ANALYTICS_URL", "duckdb:///data/runtime/ra.duckdb"),
            qdrant_url=_env("QDRANT_URL", "local:///data/runtime/qdrant"),
            mask_key_file=_env("MASK_KEY_FILE"),
            vault_key_file=_env("VAULT_KEY_FILE"),
            jwt_key_file=_env("JWT_KEY_FILE"),
            landing_dir=_env("LANDING_DIR", "data/landing"),
            ref_dir=_env("REF_DIR", "data/landing/ref"),
            anthropic_api_key=_env("ANTHROPIC_API_KEY"),
            ocs_url=_env("OCS_URL", "http://localhost:8090"),
        )
