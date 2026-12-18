"""OCS(代役)の HTTP クライアント。docs/reference/contracts.md 4.3。

平文の MSISDN を送るのはここだけ。例外の文とログには、平文も応答の本文も入れない。
`http` に httpx.Client と同じインターフェース(.request)を持つものを渡せる(テストでは FastAPI の TestClient)。
"""
from __future__ import annotations

import time
from typing import Any

import httpx


class OcsError(Exception):
    """OCS が断った(4xx)。やり直しても変わらない。"""

    def __init__(self, status: int, operation: str):
        super().__init__(f"OCS {operation} -> {status}")
        self.status, self.operation = status, operation


class OcsUnavailable(Exception):
    """OCS に届かない、または 5xx。あとでやり直す。"""

    def __init__(self, operation: str, cause: str):
        super().__init__(f"OCS {operation} unavailable ({cause})")
        self.operation = operation


class OcsClient:
    def __init__(self, base_url: str = "", http: Any = None, timeout: float = 10.0,
                 retries: int = 3, backoff: float = 0.2):
        self._http = http or httpx.Client(base_url=base_url, timeout=timeout)
        self._retries, self._backoff = retries, backoff

    def _call(self, method: str, path: str, operation: str, json: dict[str, Any] | None = None) -> dict[str, Any]:
        last = "unknown"
        for attempt in range(self._retries):
            try:
                resp = self._http.request(method, path, json=json)
            except httpx.HTTPError as exc:
                last = type(exc).__name__
            else:
                if resp.status_code < 400:
                    body = resp.json() if resp.content else {}
                    return body if isinstance(body, dict) else {"value": body}
                if resp.status_code < 500:
                    raise OcsError(resp.status_code, operation)
                last = f"http_{resp.status_code}"
            if attempt + 1 < self._retries:
                time.sleep(self._backoff * (2 ** attempt))
        raise OcsUnavailable(operation, last)

    # --- 補償 ---
    def credit(self, idempotency_key: str, msisdn: str, amount: float, reason: str) -> dict[str, Any]:
        """同じ idempotency_key なら、OCS は同じ結果を返す(2回足さない)。"""
        return self._call("POST", "/credits", "credit", {
            "idempotency_key": idempotency_key, "msisdn": msisdn, "amount": amount, "reason": reason})

    def get_credit(self, credit_id: str) -> dict[str, Any]:
        """補償1件のいまの状態(読むだけ)。突き合わせに使う。"""
        return self._call("GET", f"/credits/{credit_id}", "get_credit")

    def reverse_credit(self, credit_id: str) -> dict[str, Any]:
        return self._call("POST", f"/credits/{credit_id}/reverse", "reverse_credit")

    def balance(self, msisdn: str) -> dict[str, Any]:
        return self._call("GET", f"/balances/{msisdn}", "balance")

    # --- 料金設定 ---
    def tariff_config(self, tariff_id: str) -> dict[str, Any]:
        return self._call("GET", f"/tariff-config/{tariff_id}", "tariff_config")

    def rollback_tariff(self, tariff_id: str, to_version: str) -> dict[str, Any]:
        version: Any = int(to_version) if str(to_version).isdigit() else to_version
        return self._call("POST", f"/tariff-config/{tariff_id}/rollback", "rollback_tariff",
                          {"to_version": version})

    # --- 精算 ---
    def settlement_hold(self, partner_id: str, usage_date: str) -> dict[str, Any]:
        return self._call("POST", "/settlement-holds", "settlement_hold",
                          {"partner_id": partner_id, "usage_date": usage_date})

    def release_settlement_hold(self, hold_ref: str) -> dict[str, Any]:
        """保留を解く(何度呼んでも同じ結果)。"""
        return self._call("POST", f"/settlement-holds/{hold_ref}/release", "release_settlement_hold")


def ocs_failure_reason(status: int) -> str:
    """OCS が断ったときの理由の code(HTTP の状態から。本文は使わない: 番号が書き返されうる)。"""
    return {404: "ocs_not_found", 409: "ocs_conflict", 422: "ocs_rejected"}.get(status, "ocs_refused")


def credit_id_of(body: dict[str, Any]) -> str | None:
    """応答から補償の ID を取り出す。"""
    for key in ("credit_id", "id"):
        if body.get(key) is not None:
            return str(body[key])
    return None


def version_of(body: dict[str, Any]) -> str | None:
    for key in ("active_version", "config_version", "version"):
        if body.get(key) is not None:
            return str(body[key])
    return None
