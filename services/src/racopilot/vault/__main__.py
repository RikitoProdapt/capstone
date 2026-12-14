"""保管庫のサービスを起動する。`uv run python -m racopilot.vault`

待ち受けは `VAULT_HOST`(既定 127.0.0.1)と `VAULT_PORT`(既定 8091)。コンテナでは `VAULT_HOST=0.0.0.0` にし、
公開 API のコンテナからだけ届くネットワークに置く。アクセスログは切る(本文は平文を含む)。
要るもの: `VAULT_PG_DSN`、`VAULT_KEY_FILE`、`VAULT_SERVICE_TOKEN_FILE`。
"""
from __future__ import annotations

import logging
import os

import uvicorn

if __name__ == "__main__":
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"),
                        format="%(asctime)s %(levelname)s %(name)s %(message)s")
    uvicorn.run("racopilot.vault.app:create_app_from_env", factory=True,
                host=os.environ.get("VAULT_HOST", "127.0.0.1"), port=int(os.environ.get("VAULT_PORT", "8091")),
                access_log=False)
