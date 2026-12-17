"""窓口の CRM(苦情の正本を持つ所)の代役。本番には無い。

    uv run uvicorn opsim.crm:app --port 8091

- 収益保証の側の実行役が、苦情の状態の更新(原因の確定、補償済み、取り消し)を `POST /complaint-updates` で送る。
  同じ `update_id` は 1 回だけ受ける(送り直しても状態は変わらない)。
- `GET /complaints/{complaint_id}` で、その苦情の今の状態と、受けた更新の履歴を返す(確かめ用)。
- 状態は SQLite のファイルに持つ(`OPSIM_CRM_DB`、既定 `data/generated/crm_state.sqlite`)。
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from pathlib import Path

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from .common import ts

_SCHEMA = """
CREATE TABLE IF NOT EXISTS complaint_update (
  update_id INTEGER PRIMARY KEY, complaint_id TEXT NOT NULL, event TEXT NOT NULL, incident_id TEXT NOT NULL,
  status TEXT NOT NULL, body TEXT NOT NULL, received_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS complaint_update_by_complaint ON complaint_update (complaint_id, update_id);
"""


class Update(BaseModel):
    update_id: int
    event: str
    complaint_id: str
    incident_id: str
    cause: str
    status: str
    adjustment_id: str | None = None


def create_app(db_path: Path) -> FastAPI:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.executescript(_SCHEMA)
    lock = threading.Lock()
    app = FastAPI(title="opsim CRM")

    @app.post("/complaint-updates")
    def receive(u: Update) -> dict:
        with lock, conn:
            cur = conn.execute(
                "INSERT OR IGNORE INTO complaint_update VALUES (?,?,?,?,?,?,?)",
                (u.update_id, u.complaint_id, u.event, u.incident_id, u.status, u.model_dump_json(),
                 ts(int(time.time()))))
        return {"accepted": cur.rowcount == 1}

    @app.get("/complaints/{complaint_id}")
    def complaint(complaint_id: str) -> dict:
        with lock:
            rows = conn.execute("SELECT body, received_at FROM complaint_update WHERE complaint_id = ?"
                                " ORDER BY update_id", (complaint_id,)).fetchall()
        if not rows:
            raise HTTPException(404, "no updates")
        history = [{**json.loads(b), "received_at": r} for b, r in rows]
        # 苦情は複数のインシデントに結び付きうる。インシデントごとの最新の状態を返す
        return {"complaint_id": complaint_id, "status_by_incident": {h["incident_id"]: h["status"] for h in history},
                "history": history}

    return app


def __getattr__(name: str):
    # uvicorn が `opsim.crm:app` を読んだときに初めて作る(試験で読み込んだだけではファイルを作らない)
    if name == "app":
        global app
        app = create_app(Path(os.environ.get("OPSIM_CRM_DB", "data/generated/crm_state.sqlite")))
        return app
    raise AttributeError(name)
