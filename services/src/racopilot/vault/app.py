"""保管庫の小さな HTTP の口。内部の呼び出し元(公開 API のサービス)だけが使う。

- 権限(`unmask`)の確認と監査記録は、呼ぶ側の API が先に済ませる。
- それとは別に、保管庫もサービス用の資格情報を求める(`VAULT_SERVICE_TOKEN` か `VAULT_SERVICE_TOKEN_FILE`)。
- 応答の本文以外(ログ、エラーの文)に平文を出さない。

起動: `uvicorn racopilot.vault.app:create_app_from_env --factory --port 8091`
"""
from __future__ import annotations

import hmac
import os
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

from ..config import Settings
from .store import Vault, load_vault_key


class UnmaskRequest(BaseModel):
    token: str = Field(min_length=4, max_length=80, pattern=r"^[A-Za-z0-9_.\-]+$")
    include_kyc: bool = False


def read_service_token() -> str:
    value = os.environ.get("VAULT_SERVICE_TOKEN") or ""
    path = os.environ.get("VAULT_SERVICE_TOKEN_FILE")
    if not value and path:
        value = Path(path).read_text(encoding="utf-8").strip()
    if len(value) < 16:
        raise RuntimeError("保管庫のサービス用の資格情報が設定されていない(16文字以上)")
    return value


def create_app(vault: Vault, service_token: str) -> FastAPI:
    app = FastAPI(title="racopilot vault", docs_url=None, redoc_url=None, openapi_url=None)
    expected = service_token.encode("utf-8")

    def check(authorization: str | None) -> None:
        scheme, _, given = (authorization or "").partition(" ")
        if scheme.lower() != "bearer" or not hmac.compare_digest(given.strip().encode("utf-8"), expected):
            raise HTTPException(status_code=401, detail="unauthorized")

    @app.post("/unmask")
    def unmask(body: UnmaskRequest, authorization: str | None = Header(default=None)) -> dict:
        check(authorization)
        found = vault.unmask(body.token)
        if found is None:
            raise HTTPException(status_code=404, detail="unknown token")
        if body.include_kyc and found["kind"] == "msisdn":
            found["kyc"] = vault.get_kyc(body.token)
        return found

    @app.get("/healthz")
    def healthz() -> dict:
        return {"ok": True}

    return app


def create_app_from_env() -> FastAPI:
    settings = Settings.from_env()
    if not settings.vault_pg_dsn:
        raise RuntimeError("VAULT_PG_DSN が設定されていない")
    return create_app(Vault(settings.vault_pg_dsn, load_vault_key(settings.vault_key_file)), read_service_token())
