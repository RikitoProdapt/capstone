"""OCS(課金システム)の代役。取り決め 4.3。

    uv run uvicorn opsim.ocs:app --port 8090

- 状態は SQLite のファイルに持つ(`OPSIM_OCS_DB`、既定 `data/generated/ocs_state.sqlite`)。
- 初期状態は `OPSIM_DATA_DIR`(既定 `data/generated`)の `ocs_seed.json` から読む。
  残高は期間の終わりの残高、料金設定は問題のリリースまで入った版の履歴。
- 金額は内部では整数のパイサ。API では小数2桁の数値。
"""

from __future__ import annotations

import contextlib
import csv
import hashlib
import json
import os
import re
import sqlite3
import threading
import time
import uuid
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .common import RATING_GROUPS, resolve, to_paise, ts

_SCHEMA = """
CREATE TABLE IF NOT EXISTS subscriber (msisdn TEXT PRIMARY KEY, balance INTEGER NOT NULL, tariff_id TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS credit (
  credit_id TEXT PRIMARY KEY, idempotency_key TEXT UNIQUE NOT NULL, request_hash TEXT NOT NULL,
  msisdn TEXT NOT NULL, amount INTEGER NOT NULL, reason TEXT NOT NULL, status TEXT NOT NULL,
  balance_before INTEGER NOT NULL, balance_after INTEGER NOT NULL, created_at TEXT NOT NULL,
  reversed_at TEXT, balance_after_reversal INTEGER);
CREATE TABLE IF NOT EXISTS tariff_version (
  tariff_id TEXT NOT NULL, config_version INTEGER NOT NULL, released_at TEXT, released_by TEXT,
  change_ref TEXT, note TEXT, rates TEXT NOT NULL, zero_rated TEXT NOT NULL,
  PRIMARY KEY (tariff_id, config_version));
CREATE TABLE IF NOT EXISTS tariff_active (tariff_id TEXT PRIMARY KEY, config_version INTEGER NOT NULL, updated_at TEXT);
CREATE TABLE IF NOT EXISTS tariff_history (
  id INTEGER PRIMARY KEY AUTOINCREMENT, tariff_id TEXT, action TEXT, from_version INTEGER, to_version INTEGER, at TEXT);
CREATE TABLE IF NOT EXISTS settlement_hold (
  hold_id TEXT PRIMARY KEY, partner_id TEXT NOT NULL, usage_date TEXT NOT NULL, status TEXT NOT NULL, created_at TEXT NOT NULL,
  UNIQUE (partner_id, usage_date));
CREATE TABLE IF NOT EXISTS fault (
  fault_id TEXT PRIMARY KEY, mode TEXT NOT NULL, path_prefix TEXT NOT NULL, method TEXT, status INTEGER,
  delay_ms INTEGER, remaining INTEGER, created_at TEXT);
CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT);
"""


def _now() -> str:
    return ts(int(time.time()))


def _amount(paise: int) -> float:
    return round(paise / 100, 2)


def normalize_msisdn(raw: str) -> str:
    """数字だけにし、先頭の 91 か 0 を除いて10桁にする(取り決め 3 と同じ)。"""
    d = re.sub(r"\D", "", raw)
    if len(d) == 12 and d.startswith("91"):
        d = d[2:]
    elif len(d) == 11 and d.startswith("0"):
        d = d[1:]
    return d


class CreditIn(BaseModel):
    idempotency_key: str = Field(min_length=1, max_length=200)
    msisdn: str = Field(min_length=10, max_length=16)
    amount: float = Field(gt=0, le=100000)
    reason: str = Field(min_length=1, max_length=500)


class RollbackIn(BaseModel):
    to_version: int = Field(ge=1)


class RateIn(BaseModel):
    unit_size: int = Field(ge=1)
    price_per_unit: float = Field(ge=0)


class ReleaseIn(BaseModel):
    rates: dict[str, RateIn]
    released_by: str = Field(min_length=1, max_length=100)
    note: str = Field(default="", max_length=300)
    change_ref: str = Field(default="", max_length=50)


class HoldIn(BaseModel):
    partner_id: str = Field(min_length=1, max_length=8)
    usage_date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")


class FaultIn(BaseModel):
    """障害の注入。

    mode:
      error             … 処理せずに status を返す
      latency           … delay_ms 待ってから処理する
      error_after_apply … 処理はするが、応答は status にすり替える(書き込みは済んでいるのに失敗に見える)
    count を付けると、その回数だけ効く。付けなければ消すまで効く。
    """

    mode: str = Field(pattern=r"^(error|latency|error_after_apply)$")
    path_prefix: str = Field(default="/", max_length=100)
    method: str | None = Field(default=None, pattern=r"^(GET|POST)$")
    status: int = Field(default=503, ge=400, le=599)
    delay_ms: int = Field(default=0, ge=0, le=60000)
    count: int | None = Field(default=None, ge=1)


class Store:
    def __init__(self, db_path: Path, seed_path: Path | None):
        self.db_path = db_path
        self.lock = threading.Lock()
        db_path.parent.mkdir(parents=True, exist_ok=True)
        with self.conn() as c:
            c.executescript(_SCHEMA)
            loaded = c.execute("SELECT v FROM meta WHERE k='seeded'").fetchone()
        if not loaded and seed_path is not None and seed_path.exists():
            self.load_seed(seed_path)

    @contextlib.contextmanager
    def conn(self):
        """自動コミットの接続。書き込みは BEGIN IMMEDIATE 〜 COMMIT を明示する。"""
        c = sqlite3.connect(self.db_path, timeout=30, isolation_level=None)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        try:
            yield c
        finally:
            c.close()

    def load_seed(self, seed_path: Path) -> None:
        seed = json.loads(seed_path.read_text(encoding="utf-8"))
        with self.lock, self.conn() as c:
            c.execute("BEGIN IMMEDIATE")
            # 加入者の残高は、隣の CSV(msisdn,balance,tariff_id)。本番の人数でも読めるように1行ずつ
            with open(seed_path.parent / seed["subscribers_file"], newline="", encoding="utf-8") as f:
                rows = csv.reader(f)
                next(rows)
                c.executemany(
                    "INSERT OR REPLACE INTO subscriber VALUES (?,?,?,?)",
                    ((m, to_paise(bal), tid, seed["as_of"]) for m, bal, tid in rows),
                )
            latest: dict[str, int] = {}
            for r in seed["tariff_config"]:
                rates = {rg: [v["unit_size"], to_paise(v["price_per_unit"])] for rg, v in r["rates"].items()}
                c.execute(
                    "INSERT OR REPLACE INTO tariff_version VALUES (?,?,?,?,?,?,?,?)",
                    (r["tariff_id"], r["config_version"], r["released_at"], r["released_by"], r.get("change_ref", ""),
                     r.get("note", ""), json.dumps(rates), json.dumps(r["zero_rated_groups"])),
                )
                c.execute(
                    "INSERT INTO tariff_history (tariff_id, action, from_version, to_version, at) VALUES (?,?,?,?,?)",
                    (r["tariff_id"], "release", latest.get(r["tariff_id"]), r["config_version"], r["released_at"]),
                )
                latest[r["tariff_id"]] = max(latest.get(r["tariff_id"], 0), r["config_version"])
            c.executemany(
                "INSERT OR REPLACE INTO tariff_active VALUES (?,?,?)", [(t, v, seed["as_of"]) for t, v in latest.items()]
            )
            c.execute("INSERT OR REPLACE INTO meta VALUES ('seeded', ?)", (seed["as_of"],))
            c.execute("COMMIT")


def _tariff_view(c: sqlite3.Connection, tariff_id: str) -> dict:
    active = c.execute("SELECT * FROM tariff_active WHERE tariff_id=?", (tariff_id,)).fetchone()
    if active is None:
        raise HTTPException(404, "unknown tariff")
    versions = c.execute("SELECT * FROM tariff_version WHERE tariff_id=? ORDER BY config_version", (tariff_id,)).fetchall()

    def rates(row) -> list[dict]:
        return [
            {"service": RATING_GROUPS[rg][0], "rating_group": rg, "unit": RATING_GROUPS[rg][1], "unit_size": us, "price_per_unit": _amount(p)}
            for rg, (us, p) in json.loads(row["rates"]).items()
        ]

    cur = next(v for v in versions if v["config_version"] == active["config_version"])
    history = c.execute("SELECT action, from_version, to_version, at FROM tariff_history WHERE tariff_id=? ORDER BY id", (tariff_id,)).fetchall()
    return {
        "tariff_id": tariff_id,
        "active_version": active["config_version"],
        "updated_at": active["updated_at"],
        "rates": rates(cur),
        "zero_rated_groups": json.loads(cur["zero_rated"]),
        "versions": [
            {
                "config_version": v["config_version"], "released_at": v["released_at"], "released_by": v["released_by"],
                "change_ref": v["change_ref"], "note": v["note"], "rates": rates(v),
                "zero_rated_groups": json.loads(v["zero_rated"]),
            }
            for v in versions
        ],
        "history": [dict(h) for h in history],
    }


def _credit_view(row) -> dict:
    out = {
        "credit_id": row["credit_id"], "idempotency_key": row["idempotency_key"], "msisdn": row["msisdn"],
        "amount": _amount(row["amount"]), "reason": row["reason"], "status": row["status"],
        "balance_before": _amount(row["balance_before"]), "balance_after": _amount(row["balance_after"]),
        "created_at": row["created_at"],
    }
    if row["status"] == "reversed":
        out["reversed_at"] = row["reversed_at"]
        out["balance_after_reversal"] = _amount(row["balance_after_reversal"])
    return out


def create_app(db_path: Path | None = None, seed_path: Path | None = None) -> FastAPI:
    data_dir = resolve(os.environ.get("OPSIM_DATA_DIR", "data/generated"))
    db_path = db_path or resolve(os.environ.get("OPSIM_OCS_DB", str(data_dir / "ocs_state.sqlite")))
    seed_path = seed_path or data_dir / "ocs_seed.json"
    store = Store(db_path, seed_path)
    app = FastAPI(title="OCS stand-in", version="0.1.0")
    app.state.store = store

    @app.middleware("http")
    async def faults(request: Request, call_next):
        path = request.url.path
        if path.startswith("/faults") or path == "/health":
            return await call_next(request)
        hit = None
        with store.lock, store.conn() as c:
            for f in c.execute("SELECT * FROM fault ORDER BY created_at, fault_id").fetchall():
                if path.startswith(f["path_prefix"]) and (f["method"] is None or f["method"] == request.method):
                    hit = dict(f)
                    if f["remaining"] is not None:
                        if f["remaining"] <= 1:
                            c.execute("DELETE FROM fault WHERE fault_id=?", (f["fault_id"],))
                        else:
                            c.execute("UPDATE fault SET remaining=remaining-1 WHERE fault_id=?", (f["fault_id"],))
                    break
        if hit is None:
            return await call_next(request)
        body = {"detail": "injected fault", "fault_id": hit["fault_id"], "mode": hit["mode"]}
        if hit["mode"] == "error":
            return JSONResponse(body, status_code=hit["status"])
        if hit["mode"] == "latency":
            import asyncio

            await asyncio.sleep(hit["delay_ms"] / 1000)
            return await call_next(request)
        await call_next(request)  # 処理は済ませて、応答だけ失敗にする
        return JSONResponse(body, status_code=hit["status"])

    @app.get("/health")
    def health():
        with store.conn() as c:
            n = c.execute("SELECT COUNT(*) FROM subscriber").fetchone()[0]
            seeded = c.execute("SELECT v FROM meta WHERE k='seeded'").fetchone()
        return {"status": "ok", "subscribers": n, "seeded_as_of": seeded[0] if seeded else None}

    @app.get("/balances/{msisdn}")
    def balance(msisdn: str):
        m = normalize_msisdn(msisdn)
        with store.conn() as c:
            row = c.execute("SELECT * FROM subscriber WHERE msisdn=?", (m,)).fetchone()
        if row is None:
            raise HTTPException(404, "unknown subscriber")
        return {"msisdn": m, "balance": _amount(row["balance"]), "tariff_id": row["tariff_id"], "as_of": row["updated_at"]}

    @app.post("/credits")
    def credit(body: CreditIn):
        m = normalize_msisdn(body.msisdn)
        paise = round(body.amount * 100)
        if abs(body.amount * 100 - paise) > 1e-6:
            raise HTTPException(422, "amount must have at most 2 decimals")
        req_hash = hashlib.sha256(f"{m}|{paise}|{body.reason}".encode()).hexdigest()
        with store.lock, store.conn() as c:
            c.execute("BEGIN IMMEDIATE")
            try:
                prior = c.execute("SELECT * FROM credit WHERE idempotency_key=?", (body.idempotency_key,)).fetchone()
                if prior is not None:
                    c.execute("ROLLBACK")
                    if prior["request_hash"] != req_hash:
                        raise HTTPException(409, "idempotency_key was used with a different request")
                    return JSONResponse(_credit_view(prior), headers={"Idempotent-Replay": "true"})
                sub = c.execute("SELECT balance FROM subscriber WHERE msisdn=?", (m,)).fetchone()
                if sub is None:
                    c.execute("ROLLBACK")
                    raise HTTPException(404, "unknown subscriber")
                now = _now()
                cid = "CR-" + uuid.uuid4().hex[:16]
                before, after = sub["balance"], sub["balance"] + paise
                c.execute("UPDATE subscriber SET balance=?, updated_at=? WHERE msisdn=?", (after, now, m))
                c.execute(
                    "INSERT INTO credit VALUES (?,?,?,?,?,?,?,?,?,?,NULL,NULL)",
                    (cid, body.idempotency_key, req_hash, m, paise, body.reason, "applied", before, after, now),
                )
                row = c.execute("SELECT * FROM credit WHERE credit_id=?", (cid,)).fetchone()
                c.execute("COMMIT")
            except sqlite3.Error:
                c.execute("ROLLBACK")
                raise
        return JSONResponse(_credit_view(row), status_code=201)

    @app.get("/credits/{credit_id}")
    def get_credit(credit_id: str):
        with store.conn() as c:
            row = c.execute("SELECT * FROM credit WHERE credit_id=?", (credit_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "unknown credit")
        return _credit_view(row)

    @app.post("/credits/{credit_id}/reverse")
    def reverse(credit_id: str):
        with store.lock, store.conn() as c:
            c.execute("BEGIN IMMEDIATE")
            row = c.execute("SELECT * FROM credit WHERE credit_id=?", (credit_id,)).fetchone()
            if row is None:
                c.execute("ROLLBACK")
                raise HTTPException(404, "unknown credit")
            if row["status"] != "reversed":  # 2回目以降は同じ結果を返すだけ
                now = _now()
                bal = c.execute("SELECT balance FROM subscriber WHERE msisdn=?", (row["msisdn"],)).fetchone()["balance"]
                c.execute("UPDATE subscriber SET balance=?, updated_at=? WHERE msisdn=?", (bal - row["amount"], now, row["msisdn"]))
                c.execute(
                    "UPDATE credit SET status='reversed', reversed_at=?, balance_after_reversal=? WHERE credit_id=?",
                    (now, bal - row["amount"], credit_id),
                )
                row = c.execute("SELECT * FROM credit WHERE credit_id=?", (credit_id,)).fetchone()
            c.execute("COMMIT")
        return _credit_view(row)

    @app.get("/tariff-config/{tariff_id}")
    def tariff_config(tariff_id: str):
        with store.conn() as c:
            return _tariff_view(c, tariff_id)

    @app.post("/tariff-config/{tariff_id}/rollback")
    def rollback(tariff_id: str, body: RollbackIn):
        with store.lock, store.conn() as c:
            c.execute("BEGIN IMMEDIATE")
            active = c.execute("SELECT config_version FROM tariff_active WHERE tariff_id=?", (tariff_id,)).fetchone()
            if active is None:
                c.execute("ROLLBACK")
                raise HTTPException(404, "unknown tariff")
            target = c.execute(
                "SELECT 1 FROM tariff_version WHERE tariff_id=? AND config_version=?", (tariff_id, body.to_version)
            ).fetchone()
            if target is None:
                c.execute("ROLLBACK")
                raise HTTPException(404, "unknown config version")
            previous = active["config_version"]
            if previous != body.to_version:  # 同じ版への巻き戻しは何もしない
                now = _now()
                c.execute("UPDATE tariff_active SET config_version=?, updated_at=? WHERE tariff_id=?", (body.to_version, now, tariff_id))
                c.execute(
                    "INSERT INTO tariff_history (tariff_id, action, from_version, to_version, at) VALUES (?,?,?,?,?)",
                    (tariff_id, "rollback", previous, body.to_version, now),
                )
            c.execute("COMMIT")
            view = _tariff_view(c, tariff_id)
        view["previous_version"] = previous
        view["changed"] = previous != body.to_version
        return view

    @app.post("/tariff-config/{tariff_id}/release", status_code=201)
    def release(tariff_id: str, body: ReleaseIn):
        """新しい版を出す(取り決めにない追加。復旧の訓練で悪いリリースを再現するために使う)。"""
        unknown = sorted(set(body.rates) - set(RATING_GROUPS))
        if unknown:
            raise HTTPException(422, f"unknown rating groups: {unknown}")
        with store.lock, store.conn() as c:
            c.execute("BEGIN IMMEDIATE")
            active = c.execute("SELECT config_version FROM tariff_active WHERE tariff_id=?", (tariff_id,)).fetchone()
            if active is None:
                c.execute("ROLLBACK")
                raise HTTPException(404, "unknown tariff")
            cur = c.execute(
                "SELECT * FROM tariff_version WHERE tariff_id=? AND config_version=?", (tariff_id, active["config_version"])
            ).fetchone()
            rates = json.loads(cur["rates"])
            for rg, r in body.rates.items():
                rates[rg] = [r.unit_size, round(r.price_per_unit * 100)]
            new = c.execute("SELECT MAX(config_version) FROM tariff_version WHERE tariff_id=?", (tariff_id,)).fetchone()[0] + 1
            now = _now()
            c.execute(
                "INSERT INTO tariff_version VALUES (?,?,?,?,?,?,?,?)",
                (tariff_id, new, now, body.released_by, body.change_ref, body.note, json.dumps(rates), cur["zero_rated"]),
            )
            c.execute("UPDATE tariff_active SET config_version=?, updated_at=? WHERE tariff_id=?", (new, now, tariff_id))
            c.execute(
                "INSERT INTO tariff_history (tariff_id, action, from_version, to_version, at) VALUES (?,?,?,?,?)",
                (tariff_id, "release", active["config_version"], new, now),
            )
            c.execute("COMMIT")
            return _tariff_view(c, tariff_id)

    @app.post("/settlement-holds")
    def hold(body: HoldIn):
        with store.lock, store.conn() as c:
            c.execute("BEGIN IMMEDIATE")
            row = c.execute(
                "SELECT * FROM settlement_hold WHERE partner_id=? AND usage_date=?", (body.partner_id, body.usage_date)
            ).fetchone()
            created = row is None or row["status"] != "held"
            if row is None:
                c.execute(
                    "INSERT INTO settlement_hold VALUES (?,?,?,?,?)",
                    ("HOLD-" + uuid.uuid4().hex[:12], body.partner_id, body.usage_date, "held", _now()),
                )
            elif created:       # 解いた後に、また止める
                c.execute("UPDATE settlement_hold SET status='held', created_at=? WHERE hold_id=?", (_now(), row["hold_id"]))
            if created:
                row = c.execute(
                    "SELECT * FROM settlement_hold WHERE partner_id=? AND usage_date=?", (body.partner_id, body.usage_date)
                ).fetchone()
            c.execute("COMMIT")
        return JSONResponse(dict(row), status_code=201 if created else 200)

    @app.post("/settlement-holds/{hold_id}/release")
    def release(hold_id: str):
        """保留を解く。解いた保留をもう一度解いても同じ結果(冪等)。"""
        with store.lock, store.conn() as c:
            c.execute("BEGIN IMMEDIATE")
            row = c.execute("SELECT * FROM settlement_hold WHERE hold_id=?", (hold_id,)).fetchone()
            if row is None:
                c.execute("ROLLBACK")
                return JSONResponse({"error": "unknown hold"}, status_code=404)
            c.execute("UPDATE settlement_hold SET status='released' WHERE hold_id=?", (hold_id,))
            row = c.execute("SELECT * FROM settlement_hold WHERE hold_id=?", (hold_id,)).fetchone()
            c.execute("COMMIT")
        return dict(row)

    @app.get("/settlement-holds")
    def holds():
        with store.conn() as c:
            return [dict(r) for r in c.execute("SELECT * FROM settlement_hold ORDER BY created_at, hold_id").fetchall()]

    @app.post("/faults", status_code=201)
    def add_fault(body: FaultIn):
        fid = "FLT-" + uuid.uuid4().hex[:10]
        with store.lock, store.conn() as c:
            c.execute(
                "INSERT INTO fault VALUES (?,?,?,?,?,?,?,?)",
                (fid, body.mode, body.path_prefix, body.method, body.status, body.delay_ms, body.count, _now()),
            )
        return {"fault_id": fid, **body.model_dump()}

    @app.get("/faults")
    def list_faults():
        with store.conn() as c:
            return [dict(r) for r in c.execute("SELECT * FROM fault ORDER BY created_at, fault_id").fetchall()]

    @app.delete("/faults")
    def clear_faults():
        with store.lock, store.conn() as c:
            n = c.execute("DELETE FROM fault").rowcount
        return {"cleared": n}

    return app


def __getattr__(name: str):
    # `opsim.ocs:app` と書かれたときに初めて作る(import しただけではファイルを作らない)。
    if name == "app":
        global app
        app = create_app()
        return app
    raise AttributeError(name)
