"""executor を別プロセスで動かす(clear zone)。承認の通知を待ち、やり残しがあれば続きから進める。

    uv run python -m racopilot.executor

要るもの: PG_DSN、VAULT_PG_DSN、VAULT_KEY_FILE、OCS_URL。CRM_URL があれば、苦情の更新を窓口の CRM に送る。
"""
from __future__ import annotations

import logging
import os

from racopilot import db, tracing
from racopilot.config import Settings
from racopilot.executor import Executor, OcsClient
from racopilot.vault import Vault, load_vault_key

if __name__ == "__main__":
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"),
                        format="%(asctime)s %(levelname)s %(name)s %(message)s")
    settings = Settings.from_env()
    if not settings.vault_pg_dsn:
        raise SystemExit("VAULT_PG_DSN が設定されていない")
    vault = Vault(settings.vault_pg_dsn, load_vault_key(settings.vault_key_file))
    pool = db.open_pool(settings.pg_dsn, max_size=2)
    crm_url = os.environ.get("CRM_URL")
    crm = None
    if crm_url:
        import httpx

        def crm(update: dict) -> None:
            httpx.post(f"{crm_url.rstrip('/')}/complaint-updates", json=update, timeout=10).raise_for_status()
    Executor(settings.pg_dsn, vault.msisdns, OcsClient(settings.ocs_url), tracing.Tracer(pool), crm=crm).listen_forever()
