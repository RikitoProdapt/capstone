"""苦情とインシデントの結び付き。決まった処理だけで、LLM は使わない(判定は triage.py)。

- 原因の確定で、影響を受けた加入者の、障害が始まった日以降に届いた苦情(インシデントの場所に料金があれば、その料金
  プランのもの)を「候補」として入れる(`link_confirmed`)。候補は related が NULL。
- dispute-triage-agentが候補の本文を読んで related を決める(`record_judgement`)。CRM に送るのは related が true の
  ものだけ。別の用件の苦情(同じ加入者の、返金の手順やチャージの問い合わせなど)を「原因が確定した」と顧客に
  伝えないため。
- 補償が突き合わせまで済んだら「補償済み」(`mark_credited`)、確定が取り消されたら「取り消し」(`withdraw`)。
- 変わるたびに送り箱(`crm_outbox`)に積み、実行役が CRM に送る(`deliver`)。
"""
from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from datetime import datetime
from typing import Any

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from racopilot.adjust.scopes import incident_scopes

log = logging.getLogger(__name__)
PREFIX = "complaint:"


def _queue(conn: Any, rows: Iterable[dict[str, Any]], event: str) -> None:
    for r in rows:
        conn.execute("INSERT INTO crm_outbox (complaint_id, payload) VALUES (%s, %s)",
                     (r["complaint_id"], Jsonb({"event": event, "complaint_id": r["complaint_id"],
                                                "incident_id": r["incident_id"], "cause": r["cause"],
                                                "status": r["status"], **(r.get("extra") or {})})))


def _candidates(conn: Any, analytics: Any, incident_id: str) -> list[dict[str, Any]]:
    """合いそうな苦情: 影響を受けた加入者の、障害の最初の記録の日以降の苦情(場所に料金があれば、その料金プランのもの)。"""
    with conn.cursor(row_factory=dict_row) as cur:
        inc = cur.execute("SELECT signature, first_alarm_at FROM incident WHERE incident_id = %s",
                          (incident_id,)).fetchone()
        if inc is None:
            return []
        scopes = incident_scopes(conn, incident_id)
        subs = sorted({r["sub_token"] for r in analytics.affected_subscribers(scopes)}) if scopes else []
        if not subs:
            return []
        plans = sorted({p["value"] for p in inc["signature"] or [] if p.get("column") == "tariff_id"})
        since = _first_event_date(conn, incident_id) or inc["first_alarm_at"].date()
        return cur.execute(
            """SELECT doc_id, sub_token FROM document
               WHERE kind = 'complaint' AND sub_token = ANY(%s) AND doc_date >= %s
                 AND (cardinality(%s::text[]) = 0 OR plan IS NULL OR plan = ANY(%s))""",
            (subs, since, plans, plans)).fetchall()


def link_confirmed(conn: Any, analytics: Any, incident_id: str, cause: str) -> dict[str, int]:
    """原因の確定で、合いそうな苦情を候補として入れる。もう結び付いていれば、原因を書き換えて確定に戻す
    (補償済みのものは補償済みのまま)。もう related と判定したものは、CRM にも送る。"""
    docs = _candidates(conn, analytics, incident_id)
    sent = []
    with conn.cursor(row_factory=dict_row) as cur:
        for d in docs:
            row = cur.execute(
                """INSERT INTO complaint_link (complaint_id, incident_id, sub_token, cause, status)
                   VALUES (%s, %s, %s, %s, 'cause_confirmed')
                   ON CONFLICT (complaint_id, incident_id) DO UPDATE
                   SET cause = EXCLUDED.cause, updated_at = now(),
                       status = CASE WHEN complaint_link.status = 'credited' THEN 'credited' ELSE 'cause_confirmed' END
                   RETURNING complaint_id, incident_id, cause, status, related""",
                (d["doc_id"].removeprefix(PREFIX), incident_id, d["sub_token"], cause)).fetchone()
            if row["related"]:
                sent.append(row)
    _queue(conn, sent, "cause_confirmed")
    return {"candidates": len(docs), "related": len(sent)}


def link_later_complaints(conn: Any, analytics: Any) -> int:
    """確定のあとに届いた苦情を、原因の確定したインシデント(確定・緩和済み)の候補に足す。足した数を返す。

    流し続けの送り手は、障害の最中にも後にも苦情を置く。確定の時点にあった苦情だけでは足りない。
    もう候補にあるものは触らない。その加入者に、突き合わせまで済んだ補償があれば「補償済み」で入れる
    (このインシデントの補償か、別件と明示していない単発の補償。mark_credited と同じ扱い)。"""
    with conn.cursor(row_factory=dict_row) as cur:
        incidents = cur.execute("SELECT incident_id, confirmed_cause FROM incident WHERE confirmed_cause IS NOT NULL"
                                " AND status IN ('confirmed', 'mitigated') ORDER BY incident_id").fetchall()
        added = 0
        for inc in incidents:
            for d in _candidates(conn, analytics, inc["incident_id"]):
                row = cur.execute(
                    """INSERT INTO complaint_link (complaint_id, incident_id, sub_token, cause, status)
                       SELECT %(c)s, %(i)s, %(s)s, %(cause)s,
                              CASE WHEN EXISTS (
                                  SELECT 1 FROM adjustment a JOIN adjustment_item it USING (adjustment_id)
                                  WHERE a.kind = 'credit' AND a.status = 'reconciled' AND it.state = 'done'
                                    AND it.sub_token = %(s)s
                                    AND (a.incident_id = %(i)s OR (a.incident_id IS NULL AND a.scope = 'single'
                                         AND NOT coalesce((a.params->>'separate')::boolean, false))))
                                   THEN 'credited' ELSE 'cause_confirmed' END
                       ON CONFLICT (complaint_id, incident_id) DO NOTHING RETURNING complaint_id""",
                    {"c": d["doc_id"].removeprefix(PREFIX), "i": inc["incident_id"], "s": d["sub_token"],
                     "cause": inc["confirmed_cause"]}).fetchone()
                added += row is not None
    return added


def _first_event_date(conn: Any, incident_id: str) -> Any:
    with conn.cursor(row_factory=dict_row) as cur:
        row = cur.execute("SELECT min(first_event_time) AS t FROM alarm WHERE incident_id = %s",
                          (incident_id,)).fetchone()
    return row["t"].date() if row and isinstance(row["t"], datetime) else None


def incident_brief(conn: Any, incident_id: str) -> dict[str, Any] | None:
    """判定に要る、インシデントの要点: どこで、いつからいつまで、どの照合が何を見つけたか(取りすぎか取り漏れか)。"""
    with conn.cursor(row_factory=dict_row) as cur:
        inc = cur.execute("SELECT incident_id, title, signature, confirmed_cause, impact FROM incident"
                          " WHERE incident_id = %s", (incident_id,)).fetchone()
        if inc is None:
            return None
        controls = cur.execute(
            """SELECT control, sum(count) AS records, sum(amount_over) AS over, sum(amount_under) AS under,
                      min(first_event_time) AS first_event, max(last_event_time) AS last_event,
                      array_remove(array_agg(DISTINCT dims->>'service'), NULL) AS services
               FROM alarm WHERE incident_id = %s GROUP BY control ORDER BY sum(count) DESC""",
            (incident_id,)).fetchall()
    return {**inc, "controls": controls}


def pending(conn: Any, limit: int = 200) -> list[dict[str, Any]]:
    """まだ判定していない候補。苦情の本文(マスク済み)を付けて、インシデントの順に返す。"""
    with conn.cursor(row_factory=dict_row) as cur:
        return cur.execute(
            """SELECT l.complaint_id, l.incident_id, d.doc_date AS received_on, d.title AS complaint_title, d.body
               FROM complaint_link l
               JOIN document d ON d.doc_id = 'complaint:' || l.complaint_id
               WHERE l.related IS NULL AND l.review IS NULL AND l.status <> 'withdrawn'
               ORDER BY l.incident_id, l.complaint_id LIMIT %s""", (limit,)).fetchall()


def record_judgement(conn: Any, complaint_id: str, incident_id: str, related: bool, reason: str,
                     judged_by: str) -> bool:
    """判定を残す。related なら、いまの状態を CRM に送る。まだ判定していなかった候補だけを書き換える。"""
    with conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
        row = cur.execute(
            """UPDATE complaint_link SET related = %s, related_reason = %s, judged_by = %s, judged_at = now(),
                      updated_at = now()
               WHERE complaint_id = %s AND incident_id = %s AND related IS NULL
               RETURNING complaint_id, incident_id, cause, status""",
            (related, reason[:300], judged_by, complaint_id, incident_id)).fetchone()
        if row is None:
            return False
        if related and row["status"] != "withdrawn":
            _queue(conn, [row], row["status"])     # 事象の名前は状態と同じ(cause_confirmed / credited)
    return True


def hold_for_review(conn: Any, complaint_id: str, incident_id: str, why: str) -> None:
    """自動では判定できない候補(本文に外に出せない値がある)を、人が見る列に回す。"""
    conn.execute("UPDATE complaint_link SET review = %s, updated_at = now()"
                 " WHERE complaint_id = %s AND incident_id = %s", (why, complaint_id, incident_id))


def withdraw(conn: Any, incident_id: str) -> int:
    """確定の取り消しで、結び付いた苦情を「取り消し」にする。CRM に送るのは related のものだけ。"""
    with conn.cursor(row_factory=dict_row) as cur:
        rows = cur.execute(
            """UPDATE complaint_link SET status = 'withdrawn', updated_at = now()
               WHERE incident_id = %s AND status <> 'withdrawn'
               RETURNING complaint_id, incident_id, cause, status, related""", (incident_id,)).fetchall()
    _queue(conn, [r for r in rows if r["related"]], "cause_withdrawn")
    return len(rows)


def mark_credited(conn: Any, incident_id: str | None, adjustment_id: str, credited: Iterable[str]) -> int:
    """補償が突き合わせまで済んだ加入者の、結び付いた苦情を「補償済み」にする。

    `incident_id` が None は、インシデントの付かない単発の補償(窓口が請求の画面で出すもの)。別件と明示していなければ、
    その加入者の取りすぎへの返金として扱い(一括の補償が差し引くのと同じ扱い)、どのインシデントの苦情も補償済みにする。"""
    tokens = sorted(set(credited))
    if not tokens:
        return 0
    with conn.cursor(row_factory=dict_row) as cur:
        rows = cur.execute(
            """UPDATE complaint_link SET status = 'credited', updated_at = now()
               WHERE (%s::text IS NULL OR incident_id = %s) AND sub_token = ANY(%s) AND status = 'cause_confirmed'
               RETURNING complaint_id, incident_id, cause, status, related""",
            (incident_id, incident_id, tokens)).fetchall()
    _queue(conn, [{**r, "extra": {"adjustment_id": adjustment_id}} for r in rows if r["related"]], "credited")
    return len(rows)


def for_subscriber(conn: Any, sub_token: str) -> list[dict[str, Any]]:
    """その加入者の苦情のうち、確定した原因のインシデントに結び付いたもの(判定待ちを含む。別の用件と判定したものは
    除く)。請求の問い合わせの側(copilot の加入者の案件、請求の画面)が見る。"""
    with conn.cursor(row_factory=dict_row) as cur:
        return cur.execute(
            """SELECT l.complaint_id, l.incident_id, l.cause, l.status, l.related, l.related_reason,
                      l.updated_at, d.doc_date AS received_on
               FROM complaint_link l LEFT JOIN document d ON d.doc_id = 'complaint:' || l.complaint_id
               WHERE l.sub_token = %s AND l.related IS NOT FALSE
               ORDER BY l.updated_at DESC, l.complaint_id""", (sub_token,)).fetchall()


def for_incident(conn: Any, incident_id: str) -> dict[str, Any]:
    """インシデントに結び付いた苦情の数。related のものは状態ごと、ほかは判定待ち・別の用件・人が見るもの。"""
    with conn.cursor(row_factory=dict_row) as cur:
        rows = cur.execute(
            """SELECT CASE WHEN related THEN status
                           WHEN related = false THEN 'unrelated'
                           WHEN review IS NOT NULL THEN 'needs_review'
                           ELSE 'pending' END AS k, count(*) AS n
               FROM complaint_link WHERE incident_id = %s GROUP BY 1""", (incident_id,)).fetchall()
    by = {r["k"]: r["n"] for r in rows}
    related = {k: by[k] for k in ("cause_confirmed", "credited", "withdrawn") if k in by}
    return {"related": sum(related.values()), "by_status": related, "pending": by.get("pending", 0),
            "unrelated": by.get("unrelated", 0), "needs_review": by.get("needs_review", 0)}


def deliver(conn: Any, send: Callable[[dict[str, Any]], None], batch: int = 100) -> int:
    """送り箱を古い順に CRM へ送る。送れなかったら試した回数を足して止め、次の回にまた送る。送れた数を返す。"""
    done = 0
    with conn.cursor(row_factory=dict_row) as cur:
        rows = cur.execute("""SELECT seq, payload FROM crm_outbox WHERE delivered_at IS NULL
                              ORDER BY seq LIMIT %s FOR UPDATE SKIP LOCKED""", (batch,)).fetchall()
        for r in rows:
            try:
                send({**r["payload"], "update_id": r["seq"]})   # CRM は update_id で二重の受け取りを除く
            except Exception as exc:  # noqa: BLE001 CRM が受けない。順番を守るため、ここで止めて次の回に送る
                cur.execute("UPDATE crm_outbox SET attempts = attempts + 1 WHERE seq = %s", (r["seq"],))
                log.warning("CRM への苦情の更新を送れなかった(次の回にまた送る): %s", type(exc).__name__)
                break
            cur.execute("UPDATE crm_outbox SET delivered_at = now(), attempts = attempts + 1 WHERE seq = %s",
                        (r["seq"],))
            done += 1
    return done
