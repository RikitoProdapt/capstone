"""承認済みの是正の実行、突き合わせ、取り消し。

- 補償は加入者1人につき1回、OCS の `POST /credits` を呼ぶ。キーは是正の ID と加入者のトークンから決まるので、
  途中で落ちてやり直しても、OCS は同じキーに同じ結果を返し、2回足されない。
- 1バッチ分の結果をまとめて確定する。落ちたら、確定していない分は次の起動で同じキーで送り直す。
- 全部終わったら executed にし、OCS の結果と1件ずつ突き合わせて reconciled にする。インシデントも更新する。
- 平文(MSISDN)は保管庫から受け取って OCS に渡すだけで、ストア、監査記録、ログ、例外の文には書かない。
- OCS が断った(4xx)とき:
  - 補償の1件 → その対象だけ failed。ほかは進める。失敗が残ると突き合わせは通らず、executed のまま
    `_attention`(人の確認待ち)になる。そこからは、やり直し(`adjust.retry`)か、実行できた分の取り消し。
  - 料金の巻き戻し・精算の保留(まだ何も実行していない)→ 是正を failed にして終わる。
- 人の確認待ち(`_attention`)の是正は、再起動しても自動では触らない(同じ突き合わせを繰り返して監査記録を増やさない)。
- 1つの是正の失敗で、ループ(`listen_forever`、`resume_all`)を止めない。
"""
from __future__ import annotations

import hashlib
import logging
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Callable, Protocol

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from racopilot import audit, tracing
from racopilot.adjust import service as adjust
from racopilot import disputes
from racopilot.search import incidents as incident_docs
from racopilot.executor.ocs import OcsError, OcsUnavailable, credit_id_of, ocs_failure_reason, version_of

log = logging.getLogger("racopilot.executor")
ACTOR = "system:executor"
MAX_UNEXPECTED_ATTEMPTS = 3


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
                 tracer: tracing.Tracer | None = None, crm: Callable[[dict[str, Any]], None] | None = None):
        self._dsn = pg_dsn
        self._resolve = resolve_tokens
        self._ocs = ocs
        self._tracer = tracer
        self._crm = crm            # 苦情の更新を窓口の CRM に送る(無ければ送り箱に残すだけ)

    # --- エントリポイント ---

    def run(self, adjustment_id: str) -> str:
        """いまの状態から進められるところまで進める。何度呼んでもよい。返り値は終わったときの状態。"""
        with psycopg.connect(self._dsn, autocommit=True, row_factory=dict_row) as lock_conn:
            got = lock_conn.execute("SELECT pg_try_advisory_lock(hashtext(%s)) AS ok",
                                    ("adjustment:" + adjustment_id,)).fetchone()["ok"]
            if not got:      # 他の実行が同じ是正を進めている
                return self._status(adjustment_id)
            try:
                return self._run_locked(adjustment_id)
            except ExecutorError:
                raise
            except Exception as exc:  # noqa: BLE001 想定していない失敗。種類だけを残す(文には中身が入りうる)
                self._unexpected(adjustment_id, type(exc).__name__)
                raise ExecutorError("是正の実行が想定外の理由で止まった") from None
            finally:
                lock_conn.execute("SELECT pg_advisory_unlock(hashtext(%s))", ("adjustment:" + adjustment_id,))

    def resume_all(self) -> list[tuple[str, str]]:
        """やり残し(承認済みで未実行、実行済みで未突き合わせ、取り消しの依頼あり)を全部進める。起動時に呼ぶ。"""
        with psycopg.connect(self._dsn, row_factory=dict_row) as conn:
            ids = [str(r["adjustment_id"]) for r in conn.execute(
                """SELECT adjustment_id FROM adjustment
                   WHERE (status IN ('approved','executed') AND NOT params ? '_attention')
                      OR (status IN ('executed','reconciled') AND params #>> '{_reversal,state}' = 'approved')
                   ORDER BY created_at""")]
        out = []
        for aid in ids:
            try:
                out.append((aid, self.run(aid)))
            except Exception as exc:  # noqa: BLE001 1つの是正の失敗で、ほかを止めない
                log.warning("是正を進められなかった(次の通知か再起動で続きから): %s %s", aid, type(exc).__name__)
                out.append((aid, self._status(aid)))
        return out

    def listen_forever(self, stop: Callable[[], bool] = lambda: False) -> None:
        """承認の通知(NOTIFY)を待って実行する。別プロセスで動かすときのエントリポイント。"""
        self.resume_all()
        with psycopg.connect(self._dsn, autocommit=True) as conn:
            conn.execute(f"LISTEN {adjust.NOTIFY_CHANNEL}")
            while not stop():
                self.deliver_complaint_updates()
                for note in conn.notifies(timeout=5.0, stop_after=1):
                    try:
                        self.run(note.payload)
                    except Exception as exc:  # noqa: BLE001 ループは止めない
                        log.warning("是正の実行を中断した。次の通知か再起動で続きから進む: %s %s",
                                    note.payload, type(exc).__name__)

    def deliver_complaint_updates(self) -> int:
        """苦情の更新の送り箱を CRM に送る(CRM が無ければ何もしない)。"""
        if self._crm is None:
            return 0
        try:
            with psycopg.connect(self._dsn) as conn:
                return disputes.deliver(conn, self._crm)
        except Exception as exc:  # noqa: BLE001 送り箱は残る。次の回にまた送る
            log.warning("苦情の更新を送れなかった: %s", type(exc).__name__)
            return 0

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

    def _unexpected(self, adjustment_id: str, error_type: str) -> None:
        """想定していない失敗を記録する。続けて3回失敗したら、人の確認待ちにして自動のやり直しを止める。"""
        try:
            with psycopg.connect(self._dsn, row_factory=dict_row) as conn:
                row = conn.execute("SELECT params FROM adjustment WHERE adjustment_id=%s FOR UPDATE",
                                   (adjustment_id,)).fetchone()
                if not row:
                    return
                params = dict(row["params"] or {})
                params["_attempts"] = int(params.get("_attempts") or 0) + 1
                parked = params["_attempts"] >= MAX_UNEXPECTED_ATTEMPTS
                if parked:
                    params["_attention"] = True
                conn.execute("UPDATE adjustment SET params=%s, updated_at=now() WHERE adjustment_id=%s",
                             (Jsonb(params), adjustment_id))
                audit.write(conn, actor=ACTOR, event="adjustment_execution_failed", outcome="error",
                            object_type="adjustment", object_id=adjustment_id,
                            detail={"operation": "unexpected", "error_type": error_type,
                                    "attempt": params["_attempts"], "resumable": not parked,
                                    "needs_attention": parked}, trace_id=params.get("_trace_id"))
        except Exception as exc:  # noqa: BLE001
            log.error("是正の失敗を記録できなかった: %s %s", adjustment_id, type(exc).__name__)

    def _park(self, adjustment_id: str, detail: dict[str, Any], trace_id: str | None) -> None:
        """人の確認待ちにする(自動では、もう触らない)。"""
        with psycopg.connect(self._dsn, row_factory=dict_row) as conn:
            adj = self._load(conn, adjustment_id)
            params = dict(adj["params"] or {})
            params["_attention"] = True
            conn.execute("UPDATE adjustment SET params=%s, updated_at=now() WHERE adjustment_id=%s",
                         (Jsonb(params), adjustment_id))
            audit.write(conn, actor=ACTOR, event="adjustment_execution_failed", outcome="error",
                        object_type="adjustment", object_id=adjustment_id,
                        detail={**detail, "resumable": False, "needs_attention": True}, trace_id=trace_id)

    def _fail(self, adjustment_id: str, exc: OcsError, trace_id: str | None) -> str:
        """OCS が断り、何も実行されなかった。是正を failed にして終わる。"""
        failure = {"operation": exc.operation, "http_status": exc.status}
        with psycopg.connect(self._dsn, row_factory=dict_row) as conn:
            adj = self._load(conn, adjustment_id)
            if adj["status"] != "approved":
                return adj["status"]
            params = dict(adj["params"] or {})
            params["_failure"] = failure
            adjust.transition(conn, adj, "failed", params=Jsonb(params))
            audit.write(conn, actor=ACTOR, event="adjustment_execution_failed", outcome="error",
                        object_type="adjustment", object_id=adjustment_id,
                        detail={**failure, "kind": adj["kind"], "resumable": False, "status": "failed"},
                        trace_id=trace_id)
        return "failed"

    def _run_locked(self, adjustment_id: str) -> str:
        with psycopg.connect(self._dsn, row_factory=dict_row) as conn:
            row = conn.execute("SELECT status, kind, params FROM adjustment WHERE adjustment_id=%s",
                               (adjustment_id,)).fetchone()
            if not row:
                raise ExecutorError("unknown adjustment")
            pending = conn.execute("SELECT count(*) AS n FROM adjustment_item WHERE adjustment_id=%s"
                                   " AND state='pending'", (adjustment_id,)).fetchone()["n"]
        params = row["params"] or {}
        reversal = params.get("_reversal") or {}
        reversing = reversal.get("state") == "approved"       # 依頼だけ(承認がそろっていない)では動かさない
        trace_id = (reversal.get("trace_id") if reversing else None) or params.get("_trace_id")
        if trace_id:
            tracing.set_trace(trace_id)
        status, attention, stage = row["status"], bool(params.get("_attention")), "execute"
        try:
            if status == "approved" and not attention:
                with self._span("adjustment.execute", adjustment_id=adjustment_id):
                    self._execute(adjustment_id)
                status = "executed"
            if status == "executed" and not reversing:
                stage = "reconcile"
                if row["status"] == "executed" and row["kind"] == "credit" and pending and not attention:
                    # やり直し(adjust.retry)で pending に戻された分を送る
                    with self._span("adjustment.execute", adjustment_id=adjustment_id, retry=True):
                        self._execute_credits(adjustment_id)
                if not attention:
                    with self._span("adjustment.reconcile", adjustment_id=adjustment_id):
                        status = self._reconcile(adjustment_id)
            if status in ("executed", "reconciled") and reversing:
                stage = "reverse"
                with self._span("adjustment.reverse", adjustment_id=adjustment_id):
                    status = self._reverse(adjustment_id)
        except OcsUnavailable as exc:
            with psycopg.connect(self._dsn, row_factory=dict_row) as conn:
                audit.write(conn, actor=ACTOR, event="adjustment_execution_failed", outcome="error",
                            object_type="adjustment", object_id=adjustment_id,
                            detail={"operation": exc.operation, "resumable": True}, trace_id=trace_id)
            raise ExecutorError("OCS に届かない。状態は保ってあるので、続きからやり直せる") from None
        except OcsError as exc:
            # OCS が断った(4xx)。やり直しても変わらない。補償の1件ごとの拒否はここには来ない(対象ごとに failed)
            if stage == "execute":
                return self._fail(adjustment_id, exc, trace_id)
            self._park(adjustment_id, {"operation": exc.operation, "http_status": exc.status, "stage": stage},
                       trace_id)
            return self._status(adjustment_id)
        return status

    # 実行

    def _execute(self, adjustment_id: str) -> None:
        with psycopg.connect(self._dsn, row_factory=dict_row) as conn:
            adj = self._load(conn, adjustment_id)
            if adj["status"] != "approved":
                return
            kind, params = adj["kind"], dict(adj["params"] or {})
        if kind == "credit":
            self._execute_credits(adjustment_id)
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

    def _execute_credits(self, adjustment_id: str) -> None:
        while True:
            with psycopg.connect(self._dsn, row_factory=dict_row) as conn:
                batch = conn.execute(
                    """SELECT sub_token, amount, batch_no, charged_from FROM adjustment_item
                       WHERE adjustment_id=%s AND state='pending'
                         AND batch_no = (SELECT min(batch_no) FROM adjustment_item
                                         WHERE adjustment_id=%s AND state='pending')
                       ORDER BY sub_token""", (adjustment_id, adjustment_id)).fetchall()
                if not batch:
                    return
                held = self._holder_checks(conn, batch)
                if held:
                    # 送らずに人に回す。同じトランザクションで監査に残す
                    with conn.cursor() as cur:
                        cur.executemany(
                            "UPDATE adjustment_item SET state='held', held_reason=%s WHERE adjustment_id=%s AND sub_token=%s",
                            [(reason, adjustment_id, tok) for tok, reason in held.items()])
                    audit.write(conn, actor=ACTOR, event="adjustment_items_held", outcome="denied",
                                object_type="adjustment", object_id=adjustment_id,
                                detail={"batch_no": batch[0]["batch_no"], "held": len(held),
                                        "reasons": sorted(set(held.values()))})
                    batch = [r for r in batch if r["sub_token"] not in held]
                    if not batch:
                        continue
                with self._span("adjustment.batch", adjustment_id=adjustment_id,
                                batch_no=batch[0]["batch_no"], items=len(batch)) as span:
                    clear = self._resolve([r["sub_token"] for r in batch])
                    # (状態, OCS の参照, 加入者, 失敗の理由, OCS の HTTP の状態)
                    results: list[tuple[str, str | None, str, str | None, int | None]] = []
                    for item in batch:
                        tok = item["sub_token"]
                        msisdn = clear.get(tok)
                        if not msisdn:
                            results.append(("failed", None, tok, "not_in_vault", None))
                            continue
                        try:
                            body = self._ocs.credit(credit_key(adjustment_id, tok), msisdn,
                                                    float(item["amount"]), f"adjustment {adjustment_id}")
                            ref = credit_id_of(body)
                            results.append(("done", ref, tok, None, None) if ref
                                           else ("failed", None, tok, "no_credit_ref", None))
                        except OcsError as exc:
                            results.append(("failed", None, tok, ocs_failure_reason(exc.status), exc.status))
                    del clear
                    # 1バッチ分をまとめて確定する。ここより前で落ちたら、このバッチは同じキーで送り直される
                    with conn.cursor() as cur:
                        cur.executemany(
                            "UPDATE adjustment_item SET state=%s, ocs_ref=%s, failure_reason=%s, failure_http_status=%s"
                            " WHERE adjustment_id=%s AND sub_token=%s",
                            [(s, ref, why, code, adjustment_id, tok) for s, ref, tok, why, code in results])
                    span["done"] = sum(1 for r in results if r[0] == "done")
                    span["failed"] = sum(1 for r in results if r[0] == "failed")
                    # バッチの確定と同じトランザクションで、監査記録に残す(どこまで実行したかが、いつでも分かる)
                    audit.write(conn, actor=ACTOR, event="adjustment_batch_executed", outcome="allowed",
                                object_type="adjustment", object_id=adjustment_id,
                                detail={"batch_no": batch[0]["batch_no"], "items": len(batch),
                                        "done": span["done"], "failed": span["failed"]})

    @staticmethod
    def _holder_checks(conn, batch: list[dict[str, Any]]) -> dict[str, str]:
        """補償を送ってよいかを、加入者台帳で確かめる。送らない加入者 -> 理由。

        番号は解約のあと別の人に割り当て直され、sub_token は番号から作るので、持ち主が替わっても同じになる。
        - not_in_ledger: 台帳に無い(今の持ち主を確かめられない)
        - deactivated: 解約済み
        - holder_changed: 今の持ち主になったのが、最初に取りすぎた記録より後(取りすぎたのは前の持ち主)。
          台帳の開通日は日付だけなので、開通日と同じ日の取りすぎも、どちらの持ち主か分からないものとして止める
        """
        tokens = [r["sub_token"] for r in batch]
        profiles = {r["sub_token"]: r for r in conn.execute(
            "SELECT sub_token, holder_since, deactivated_at FROM subscriber_profile WHERE sub_token = ANY(%s)",
            (tokens,))}
        held: dict[str, str] = {}
        for r in batch:
            prof = profiles.get(r["sub_token"])
            if prof is None:
                held[r["sub_token"]] = "not_in_ledger"
            elif prof["deactivated_at"] is not None:
                held[r["sub_token"]] = "deactivated"
            elif (r.get("charged_from") is not None and prof["holder_since"] is not None
                  and prof["holder_since"] + timedelta(days=1) > r["charged_from"]):
                held[r["sub_token"]] = "holder_changed"
        return held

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
            items = conn.execute("SELECT sub_token, amount, state, ocs_ref, held_reason FROM adjustment_item"
                                 " WHERE adjustment_id=%s ORDER BY batch_no, sub_token", (adjustment_id,)).fetchall()
        report: dict[str, Any] = {"kind": kind, "checked_at": datetime.now(timezone.utc).isoformat()}
        clean = True
        if kind == "credit":
            done = [i for i in items if i["state"] == "done"]
            failed = [i for i in items if i["state"] == "failed"]
            held = [i for i in items if i["state"] == "held"]      # 持ち主を確かめられず送らなかった。人が決める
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
                          failed_sample=[i["sub_token"] for i in failed[:20]],
                          items_held=len(held),
                          held_sample=[{"sub_token": i["sub_token"], "reason": i["held_reason"]} for i in held[:20]])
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
                # 人が見る。reconciled にはしない。確認待ちのマーカーを付け、再起動のたびに同じ突き合わせを繰り返さない
                marked = dict(adj["params"] or {})
                marked["_attention"] = True
                conn.execute("UPDATE adjustment SET params=%s WHERE adjustment_id=%s", (Jsonb(marked), adjustment_id))
                audit.write(conn, actor=ACTOR, event="adjustment_reconciled", outcome="error",
                            object_type="adjustment", object_id=adjustment_id,
                            detail={**report, "needs_attention": True})
                return "executed"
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
                incident_docs.sync(conn, [adj["incident_id"]])
                if kind == "credit":
                    # 苦情の側への連絡: 補償が届いた加入者の、結び付いた苦情を「補償済み」に
                    done = [r["sub_token"] for r in conn.execute(
                        "SELECT sub_token FROM adjustment_item WHERE adjustment_id=%s AND state='done'",
                        (adjustment_id,))]
                    disputes.mark_credited(conn, adj["incident_id"], adjustment_id, done)
            elif kind == "credit" and adj["scope"] == "single" and not params.get("separate"):
                # 窓口の単発の補償(インシデントなし)も、別件と明示していなければ、その加入者の結び付いた苦情を「補償済み」に
                done = [r["sub_token"] for r in conn.execute(
                    "SELECT sub_token FROM adjustment_item WHERE adjustment_id=%s AND state='done'", (adjustment_id,))]
                disputes.mark_credited(conn, None, adjustment_id, done)
            audit.write(conn, actor=ACTOR, event="adjustment_reconciled", outcome="allowed",
                        object_type="adjustment", object_id=adjustment_id, detail=report)
        return "reconciled"

    # 取り消し

    def _reverse(self, adjustment_id: str) -> str:
        with psycopg.connect(self._dsn, row_factory=dict_row) as conn:
            adj = self._load(conn, adjustment_id)
            kind, params = adj["kind"], dict(adj["params"] or {})
            if adj["status"] not in ("reconciled", "executed") or (params.get("_reversal") or {}).get("state") != "approved":
                return adj["status"]
            origin = adj["status"]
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
            # 止めた精算を解く(相手先が出し直した、照合の差が解けた)。保留の参照が無ければ解けない
            if not params.get("_hold_ref"):
                failed = 1
            else:
                try:
                    self._ocs.release_settlement_hold(params["_hold_ref"])
                except OcsError:
                    failed = 1
        with psycopg.connect(self._dsn, row_factory=dict_row) as conn:
            adj = self._load(conn, adjustment_id)
            reversal = params.get("_reversal") or {}
            if failed:
                audit.write(conn, actor=ACTOR, event="adjustment_reversed", outcome="error",
                            object_type="adjustment", object_id=adjustment_id,
                            detail={"kind": kind, "failed": failed, "requested_by": reversal.get("requested_by")})
                params = dict(adj["params"] or {})
                params.pop("_reversal", None)       # 依頼を消す。直してから、もう一度依頼する(承認も取り直す)
                params["_reversal_failed"] = True
                conn.execute("UPDATE adjustment SET params=%s, updated_at=now() WHERE adjustment_id=%s",
                             (Jsonb(params), adjustment_id))
                return origin
            done_params = dict(adj["params"] or {})
            done_params["_reversal"] = {**reversal, "state": "done"}
            for key in ("_attention", "_attempts"):
                done_params.pop(key, None)
            adjust.transition(conn, adj, "reversed", params=Jsonb(done_params))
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
                                "requested_by": reversal.get("requested_by"), "reason": reversal.get("reason"),
                                "approved_by": [a.get("approver") for a in reversal.get("approvals") or []],
                                "from_status": origin})
        return "reversed"
