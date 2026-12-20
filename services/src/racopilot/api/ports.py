"""ほかのコンポーネント(検索、保管庫)との境目。API と copilot はこのインターフェースだけを使う。

実物は `racopilot.search`(`HybridSearch`)と `racopilot.vault`(`Vault`)。ここには、インターフェースの形と、利用者の権限で
検索を呼ぶ関数だけを置く(検索そのものは1つだけ。ここに別の検索は持たない)。
"""
from __future__ import annotations

from datetime import date
from typing import Any, Protocol

from racopilot import audit
from racopilot.auth.policy import CIRCLE_BOUND_ROLES, Principal, enforce


class SearchPort(Protocol):
    def search(self, query: str, *, kinds: list[str] | None, plan: str | None, circle: str | None,
               date_from: date | None, date_to: date | None, limit: int,
               may_see_restricted: bool) -> dict[str, Any]:
        """{"mode": "hybrid"|"keyword", "results": [{doc_id, kind, title, body, plan, circle, doc_date,
        source_ref, score}]}"""


class VaultPort(Protocol):
    def unmask(self, token: str) -> dict[str, Any] | None:
        """{"token", "kind", "clear", "value"}(clear と value は同じ平文)。無ければ None。"""

    def msisdns(self, sub_tokens: list[str]) -> dict[str, str]:
        """sub_token -> 平文の MSISDN(executor 用)。"""


def search_for(principal: Principal, port: SearchPort, pool, query: str, *, kinds: list[str] | None = None,
               plan: str | None = None, circle: str | None = None, date_from: date | None = None,
               date_to: date | None = None, limit: int = 10) -> dict[str, Any]:
    """利用者の権限で検索する。API と copilot のツールの両方がここを通る。

    - 不正調査のメモ(restricted)を見られるのは fraud_investigator だけ。検索のコンポーネントに渡す旗に加えて、
      返ってきた結果も業務のストアでもう一度確かめて落とす(検索の索引が古くても漏らさないため)。
    - 担当の circle がある役割(care_agent)には、タリフの条項と、自分の circle の苦情だけを返す。
    """
    enforce(principal, "search.read")
    may_see_restricted = principal.has("search.restricted")
    bound = bool(principal.roles & CIRCLE_BOUND_ROLES) and not principal.has("incident.read")
    if bound:
        allowed = ["tariff_clause", "complaint"]
        kinds = [k for k in (kinds or allowed) if k in allowed] or allowed
    out = port.search(query, kinds=kinds, plan=plan, circle=circle, date_from=date_from, date_to=date_to,
                      limit=limit, may_see_restricted=may_see_restricted)
    results = [dict(r) for r in out.get("results", [])]
    ids = [r["doc_id"] for r in results if r.get("doc_id")]
    facts: dict[str, dict[str, Any]] = {}
    if ids:
        with pool.connection() as conn:
            facts = {r["doc_id"]: r for r in conn.execute(
                "SELECT doc_id, kind, restricted, circle FROM document WHERE doc_id = ANY(%s)", (ids,))}
    kept = []
    dropped_restricted = 0
    for r in results:
        fact = facts.get(r.get("doc_id"))
        if fact is None:
            continue                                     # ストアに無い文書は出さない
        if not may_see_restricted and (fact["restricted"] or fact["kind"] == "fraud_note"):
            dropped_restricted += 1
            continue
        if bound and (fact["kind"] not in ("tariff_clause", "complaint")
                      or (fact["kind"] == "complaint" and fact["circle"] != principal.circle)):
            continue
        r.pop("restricted", None)
        kept.append(r)
    asked_restricted = not may_see_restricted and "fraud_note" in (kinds or [])
    if asked_restricted or dropped_restricted:
        # 不正調査のメモを、権限なしに検索で取ろうとした(種類で指定した、または結果から落とした)。拒否として残す
        audit.write_now(pool, actor=principal.user_id, roles=principal.roles, event="access_denied", outcome="denied",
                        object_type="document", detail={"permission": "search.restricted",
                                                        "reason": "restricted_filtered",
                                                        "asked_kind": asked_restricted, "dropped": dropped_restricted})
    return {"mode": out.get("mode", "keyword"), "results": kept}
