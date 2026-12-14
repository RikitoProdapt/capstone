"""この PC で PostgreSQL を起こす(コンテナなし)。業務用の `ra` と保管庫用の `vault` を作り、表の定義を流す。

    uv run --project services python deploy/local/pg.py

起きている間、このプロセスは止まらない。Ctrl+C か終了で PostgreSQL も止まる。
接続先は `data/runtime/pg.env` に書く(`PG_DSN=…`、`VAULT_PG_DSN=…`)。ほかの部品はこのファイルを読み込む。
容器の構成では、業務用と保管庫用は別々のサーバになる。ここでは1つのサーバの別々のデータベースで代える。
"""
from __future__ import annotations

import signal
import sys
import time
from pathlib import Path

from racopilot import db

ROOT = Path(__file__).resolve().parents[2]


def main() -> int:
    runtime = ROOT / "data" / "runtime"
    runtime.mkdir(parents=True, exist_ok=True)
    server = db.start_local_postgres(runtime / "pg")
    admin = server.get_uri()
    db.create_database(admin, "ra")
    db.create_database(admin, "vault")
    pg_dsn, vault_dsn = db.dsn_for_database(admin, "ra"), db.dsn_for_database(admin, "vault")
    db.apply_schema(pg_dsn, ROOT / "store" / "postgres" / "schema.sql")
    db.apply_schema(vault_dsn, ROOT / "store" / "postgres" / "vault.sql")
    (runtime / "pg.env").write_text(f"PG_DSN={pg_dsn}\nVAULT_PG_DSN={vault_dsn}\n", encoding="utf-8")
    print("postgres: 起動した", flush=True)

    stop = False

    def on_signal(*_: object) -> None:
        nonlocal stop
        stop = True

    signal.signal(signal.SIGINT, on_signal)
    signal.signal(signal.SIGTERM, on_signal)
    try:
        while not stop:
            time.sleep(1)
    finally:
        (runtime / "pg.env").unlink(missing_ok=True)
        server.cleanup()
    return 0


if __name__ == "__main__":
    sys.exit(main())
