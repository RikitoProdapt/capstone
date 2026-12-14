"""承認済みの是正の実行、突き合わせ、取り消し。

- 補償は加入者1人につき1回、OCS の `POST /credits` を呼ぶ。キーは是正の ID と加入者のトークンから決まるので、
  途中で落ちてやり直しても、OCS は同じキーに同じ結果を返し、2回足されない。
- 1バッチ分の結果をまとめて確定する。落ちたら、確定していない分は次の起動で同じキーで送り直す。
- 全部終わったら executed にし、OCS の結果と1件ずつ突き合わせて reconciled にする。インシデントも更新する。
- 平文(MSISDN)は保管庫から受け取って OCS に渡すだけで、置き場、監査記録、ログ、例外の文には書かない。
"""
from __future__ import annotations

import hashlib
import logging
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Callable, Protocol

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from racopilot import audit, tracing
from racopilot.adjust import service as adjust
from racopilot.executor.ocs import OcsError, OcsUnavailable, credit_id_of, version_of

log = logging.getLogger("racopilot.executor")
ACTOR = "system:executor"


class TokenResolver(Protocol):
    def __call__(self, tokens: list[str]) -> dict[str, str]:
        """sub_token -> 平文の MSISDN。分からないトークンは返り値に入れない。"""


class ExecutorError(Exception):
    """実行を途中で止めた。状態はそのままなので、あとで `run` を呼べば続きから進む。"""


def credit_key(adjustment_id: str, sub_token: str) -> str:
    """補償1件のキー。同じ是正の同じ加入者なら、いつ計算しても同じ。"""
    digest = hashlib.sha256(f"{adjustment_id}\x1f{sub_token}".encode()).hexdigest()[:32]
    return f"adj-{adjustment_id}-{digest}"


class Executor:
    def __init__(self, pg_dsn: str, resolve_tokens: TokenResolver, ocs: Any,
                 tracer: tracing.Tracer | None = None):
        self._dsn = pg_dsn
        self._resolve = resolve_tokens
        self._ocs = ocs
        self._tracer = tracer

    # --- 入口 ---

    def run(self, adjustment_id: str) -> str:
        """いまの状態から進められるところまで進める。何度呼んでもよい。返り値は終わったときの状態。"""
        with psycopg.connect(self._dsn, autocommit=True, row_factory=dict_row) as lock_conn:
            got = lock_conn.execute("SELECT pg_try_advisory_lock(hashtext(%s)) AS ok",
                                    ("adjustment:" + adjustment_id,)).fetchone()["ok"]
            if not got:      # 他の実行が同じ是正を進めている
                return self._status(adjustment_id)
            try:
                return self._run_locked(adjustment_id)
            finally:
                lock_conn.execute("SELECT pg_advisory_unlock(hashtext(%s))", ("adjustment:" + adjustment_id,))

    def resume_all(self) -> list[tuple[str, str]]:
        """やり残し(承認済みで未実行、実行済みで未突き合わせ、取り消しの依頼あり)を全部進める。起動時に呼ぶ。"""
        with psycopg.connect(self._dsn, row_factory=dict_row) as conn:
            ids = [str(r["adjustment_id"]) for r in conn.execute(
                """SELECT adjustment_id FROM adjustment
                   WHERE status IN ('approved','executed')
                      OR (status = 'reconciled' AND params ? '_reversal') ORDER BY created_at""")]
        out = []
        for aid in ids:
            try:
                out.append((aid, self.run(aid)))
            except ExecutorError:
                out.append((aid, self._status(aid)))
        return out

    def listen_forever(self, stop: Callable[[], bool] = lambda: False) -> None:
        """承認の通知(NOTIFY)を待って実行する。別プロセスで動かすときの入口。"""
        self.resume_all()
        with psycopg.connect(self._dsn, autocommit=True) as conn:
            conn.execute(f"LISTEN {adjust.NOTIFY_CHANNEL}")
            while not stop():
                for note in conn.notifies(timeout=5.0, stop_after=1):
                    try:
                        self.run(note.payload)
                    except ExecutorError:
                        log.warning("是正の実行を中断した。次の通知か再起動で続きから進む: %s", note.payload)

    # --- 中身 ---

    def _status(self, adjustment_id: str) -> str:
        with psycopg.connect(self._dsn, row_factory=dict_row) as conn:
            row = conn.execute("SELECT status FROM adjustment WHERE adjustment_id=%s", (adjustment_id,)).fetchone()
            return row["status"] if row else "unknown"

    def _load(self, conn, adjustment_id: str) -> dict[str, Any]:
        row = conn.execute("SELECT * FROM adjustment WHERE adjustment_id=%s FOR UPDATE", (adjustment_id,)).fetchone()
        if not row:
            raise ExecutorError("unknown adjustment")
        row["adjustment_id"] = str(row["adjustment_id"])
        return row

    def _span(self, name: str, **attrs: Any):
        if self._tracer is None:
            from contextlib import nullcontext
            return nullcontext({})
        return self._tracer.span(name, **attrs)

    def _run_locked(self, adjustment_id: str) -> str:
        with psycopg.connect(self._dsn, row_factory=dict_row) as conn:
            row = conn.execute("SELECT status, params FROM adjustment WHERE adjustment_id=%s",
                               (adjustment_id,)).fetchone()
        if not row:
            raise ExecutorError("unknown adjustment")
        params = row["params"] or {}
        trace_id = (params.get("_reversal") or {}).get("trace_id") or params.get("_trace_id")
        if trace_id:
            tracing.set_trace(trace_id)
        status = row["status"]
        try:
            if status == "approved":
                with self._span("adjustment.execute", adjustment_id=adjustment_id):
                    self._execute(adjustment_id)
                status = "executed"
            if status == "executed":
                with self._span("adjustment.reconcile", adjustment_id=adjustment_id):
                    status = self._reconcile(adjustment_id)
            if status == "reconciled" and params.get("_reversal"):
                with self._span("adjustment.reverse", adjustment_id=adjustment_id):
                    status = self._reverse(adjustment_id)
        except OcsUnavailable as exc:
            with psycopg.connect(self._dsn, row_factory=dict_row) as conn:
                audit.write(conn, actor=ACTOR, event="adjustment_execution_failed", outcome="error",
                            object_type="adjustment", object_id=adjustment_id,
                            detail={"operation": exc.operation, "resumable": True}, trace_id=trace_id)
            raise ExecutorError("OCS に届かない。状態は保ってあるので、続きからやり直せる") from None
        return status

    # 実行

    def _execute(self, adjustment_id: str) -> None:
        with psycopg.connect(self._dsn, row_factory=dict_row) as conn:
            adj = self._load(conn, adjustment_id)
            if adj["status"] != "approved":
                return
            kind, params, reason = adj["kind"], dict(adj["params"] or {}), adj["reason"]
        if kind == "credit":
            self._execute_credits(adjustment_id, reason)
        elif kind == "tariff_rollback":
            if "_previous_version" not in params:      # やり直しのときに、巻き戻し後の版で上書きしない
                before = version_of(self._ocs.tariff_config(params["tariff_id"]))
                params["_previous_version"] = before
                with psycopg.connect(self._dsn, row_factory=dict_row) as conn:
                    conn.execute("UPDATE adjustment SET params=%s WHERE adjustment_id=%s",
                                 (Jsonb(params), adjustment_id))
            self._ocs.rollback_tariff(params["tariff_id"], str(params["to_version"]))
        elif kind == "settlement_hold":
            body = self._ocs.settlement_hold(params["partner_id"], params["usage_date"])
            params["_hold_ref"] = str(body.get("hold_id") or body.get("id") or "")
            with psycopg.connect(self._dsn, row_factory=dict_row) as conn:
                conn.execute("UPDATE adjustment SET params=%s WHERE adjustment_id=%s",
                             (Jsonb(params), adjustment_id))
        with psycopg.connect(self._dsn, row_factory=dict_row) as conn:
            adj = self._load(conn, adjustment_id)
            states = self._item_states(conn, adjustment_id)
            adjust.transition(conn, adj, "executed", executed_at=datetime.now(timezone.utc))
            audit.write(conn, actor=ACTOR, event="adjustment_executed", outcome="allowed",
                        object_type="adjustment", object_id=adjustment_id,
                        detail={"kind": kind, "items": states})

    def _execute_credits(self, adjustment_id: str, reason: str) -> None:
        while True:
            with psycopg.connect(self._dsn, row_factory=dict_row) as conn:
                batch = conn.execute(
                    """SELECT sub_token, amount, batch_no FROM adjustment_item
                       WHERE adjustment_id=%s AND state='pending'
                         AND batch_no = (SELECT min(batch_no) FROM adjustment_item
                                         WHERE adjustment_id=%s AND state='pending')
                       ORDER BY sub_token""", (adjustment_id, adjustment_id)).fetchall()
                if not batch:
                    return
                with self._span("adjustment.batch", adjustment_id=adjustment_id,
                                batch_no=batch[0]["batch_no"], items=len(batch)) as span:
                    clear = self._resolve([r["sub_token"] for r in batch])
                    results: list[tuple[str, str | None, str]] = []
                    for item in batch:
                        msisdn = clear.get(item["sub_token"])
                        if not msisdn:
                            results.append(("failed", None, item["sub_token"]))
                            continue
                        try:
                            body = self._ocs.credit(credit_key(adjustment_id, item["sub_token"]), msisdn,
                                                    float(item["amount"]), f"adjustment {adjustment_id}")
                            ref = credit_id_of(body)
                            results.append(("done" if ref else "failed", ref, item["sub_token"]))
                        except OcsError:
                            results.append(("failed", None, item["sub_token"]))
                    del clear
                    # 1バッチ分をまとめて確定する。ここより前で落ちたら、このバッチは同じキーで送り直される
                    with conn.cursor() as cur:
                        cur.executemany(
                            "UPDATE adjustment_item SET state=%s, ocs_ref=%s WHERE adjustment_id=%s AND sub_token=%s",
                            [(s, ref, adjustment_id, tok) for s, ref, tok in results])
                    span["done"] = sum(1 for s, _, _ in results if s == "done")
                    span["failed"] = sum(1 for s, _, _ in results if s == "failed")

    @staticmethod
    def _item_states(conn, adjustment_id: str) -> dict[str, int]:
        return {r["state"]: r["n"] for r in conn.execute(
            "SELECT state, count(*) AS n FROM adjustment_item WHERE adjustment_id=%s GROUP BY state",
            (adjustment_id,))}

    # 突き合わせ

    def _reconcile(self, adjustment_id: str) -> str:
        with psycopg.connect(self._dsn, row_factory=dict_row) as conn:
            adj = self._load(conn, adjustment_id)
            if adj["status"] != "executed":
                return adj["status"]
            kind, params = adj["kind"], adj["params"] or {}
            items = conn.execute("SELECT sub_token, amount, state, ocs_ref FROM adjustment_item"
                                 " WHERE adjustment_id=%s ORDER BY batch_no, sub_token", (adjustment_id,)).fetchall()
        report: dict[str, Any] = {"kind": kind, "checked_at": datetime.now(timezone.utc).isoformat()}
        clean = True
        if kind == "credit":
            done = [i for i in items if i["state"] == "done"]
            failed = [i for i in items if i["state"] == "failed"]
            mismatched: list[str] = []
            credited = Decimal("0")
            for item in done:
                try:
                    body = self._ocs.get_credit(item["ocs_ref"])      # 読むだけ。OCS の側の記録と1件ずつ比べる
                except OcsError:
                    mismatched.append(item["sub_token"])
                    continue
                amount = body.get("amount")
                same_key = body.get("idempotency_key") in (None, credit_key(adjustment_id, item["sub_token"]))
                same_amount = amount is not None and Decimal(str(amount)).quantize(Decimal("0.01")) == item["amount"]
                if same_key and same_amount and body.get("status", "applied") == "applied":
                    credited += item["amount"]
                else:
                    mismatched.append(item["sub_token"])
            requested = sum((i["amount"] for i in items), Decimal("0"))
            report.update(items_total=len(items), items_done=len(done), items_failed=len(failed),
                          amount_requested=str(requested), amount_credited=str(credited),
                          mismatched=len(mismatched), mismatched_sample=mismatched[:20],
                          failed_sample=[i["sub_token"] for i in failed[:20]])
            clean = not failed and not mismatched and len(done) == len(items)
        elif kind == "tariff_rollback":
            now_version = version_of(self._ocs.tariff_config(params["tariff_id"]))
            report.update(tariff_id=params["tariff_id"], expected_version=str(params["to_version"]),
                          actual_version=now_version, previous_version=params.get("_previous_version"))
            clean = now_version == str(params["to_version"])
        elif kind == "settlement_hold":
            report.update(partner_id=params.get("partner_id"), usage_date=params.get("usage_date"),
                          hold_ref=params.get("_hold_ref"))
            clean = bool(params.get("_hold_ref"))
        report["clean"] = clean
        with psycopg.connect(self._dsn, row_factory=dict_row) as conn:
            adj = self._load(conn, adjustment_id)
            conn.execute("UPDATE adjustment SET reconciliation=%s, updated_at=now() WHERE adjustment_id=%s",
                         (Jsonb(report), adjustment_id))
            if not clean:
                audit.write(conn, actor=ACTOR, event="adjustment_reconciled", outcome="error",
                            object_type="adjustment", object_id=adjustment_id, detail=report)
                return "executed"        # 人が見る。reconciled にはしない
            adjust.transition(conn, adj, "reconciled")
            if kind == "tariff_rollback":
                conn.execute(
                    """INSERT INTO tariff_change (tariff_id, kind, version, changed_at, source, detail)
                       VALUES (%s,'rollback',%s,now(),%s,%s) ON CONFLICT DO NOTHING""",
                    (params["tariff_id"], str(params["to_version"]), f"adjustment:{adjustment_id}",
                     Jsonb({"previous_version": params.get("_previous_version")})))
            if adj["incident_id"]:
                conn.execute("UPDATE incident SET status='mitigated', updated_at=now()"
                             " WHERE incident_id=%s AND status IN ('open','confirmed')", (adj["incident_id"],))
            audit.write(conn, actor=ACTOR, event="adjustment_reconciled", outcome="allowed",
                        object_type="adjustment", object_id=adjustment_id, detail=report)
        return "reconciled"

    # 取り消し

    def _reverse(self, adjustment_id: str) -> str:
        with psycopg.connect(self._dsn, row_factory=dict_row) as conn:
            adj = self._load(conn, adjustment_id)
            if adj["status"] != "reconciled":
                return adj["status"]
            kind, params = adj["kind"], dict(adj["params"] or {})
        failed = 0
        if kind == "credit":
            while True:
                with psycopg.connect(self._dsn, row_factory=dict_row) as conn:
                    batch = conn.execute(
                        "SELECT sub_token, ocs_ref FROM adjustment_item WHERE adjustment_id=%s AND state='done'"
                        " ORDER BY batch_no, sub_token LIMIT %s", (adjustment_id, adjust.BATCH_SIZE)).fetchall()
                    if not batch:
                        break
                    ok: list[tuple[str, str]] = []
                    for item in batch:
                        try:
                            self._ocs.reverse_credit(item["ocs_ref"])     # OCS の側で、同じ補償の取り消しは1回だけ効く
                            ok.append((adjustment_id, item["sub_token"]))
                        except OcsError as exc:
                            if exc.status == 409:                          # 既に取り消し済み(やり直しのとき)
                                ok.append((adjustment_id, item["sub_token"]))
                            else:
                                failed += 1
                    with conn.cursor() as cur:
                        cur.executemany("UPDATE adjustment_item SET state='reversed'"
                                        " WHERE adjustment_id=%s AND sub_token=%s", ok)
                    if failed:
                        break
        elif kind == "tariff_rollback":
            previous = params.get("_previous_version")
            if not previous:
                failed = 1
            else:
                self._ocs.rollback_tariff(params["tariff_id"], str(previous))
        elif kind == "settlement_hold":
            failed = 1       # OCS の代役(契約 4.3)に、保留を解く口が無い
        with psycopg.connect(self._dsn, row_factory=dict_row) as conn:
            adj = self._load(conn, adjustment_id)
            reversal = params.get("_reversal") or {}
            if failed:
                audit.write(conn, actor=ACTOR, event="adjustment_reversed", outcome="error",
                            object_type="adjustment", object_id=adjustment_id,
                            detail={"kind": kind, "failed": failed, "requested_by": reversal.get("requested_by")})
                params.pop("_reversal", None)       # 依頼を消す。直してから、もう一度依頼する
                params["_reversal_failed"] = True
                conn.execute("UPDATE adjustment SET params=%s, updated_at=now() WHERE adjustment_id=%s",
                             (Jsonb(params), adjustment_id))
                return "reconciled"
            adjust.transition(conn, adj, "reversed")
            if kind == "tariff_rollback":
                conn.execute(
                    """INSERT INTO tariff_change (tariff_id, kind, version, changed_at, source, detail)
                       VALUES (%s,'rollback',%s,now(),%s,%s) ON CONFLICT DO NOTHING""",
                    (params["tariff_id"], str(params["_previous_version"]),
                     f"adjustment:{adjustment_id}:reversal", Jsonb({"reversal": True})))
            if adj["incident_id"]:
                conn.execute(
                    """UPDATE incident SET status = CASE WHEN confirmed_cause IS NULL THEN 'open' ELSE 'confirmed' END,
                                           updated_at = now()
                       WHERE incident_id=%s AND status='mitigated'""", (adj["incident_id"],))
            audit.write(conn, actor=ACTOR, event="adjustment_reversed", outcome="allowed",
                        object_type="adjustment", object_id=adjustment_id,
                        detail={"kind": kind, "items": self._item_states(conn, adjustment_id),
                                "requested_by": reversal.get("requested_by"), "reason": reversal.get("reason")})
        return "reversed"
