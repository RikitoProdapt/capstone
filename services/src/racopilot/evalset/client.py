"""動いている API に聞く。評価は組み上がったシステムそのものを見るので、中の関数は呼ばない。"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
import uuid
from collections.abc import Callable
from typing import Any

# (method, path, body, headers) -> (status, json)。試験では TestClient に差し替える
Transport = Callable[[str, str, Any, dict[str, str]], tuple[int, Any]]


def http_transport(base: str, timeout: float = 180.0) -> Transport:
    def send(method: str, path: str, body: Any, headers: dict[str, str]) -> tuple[int, Any]:
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(base.rstrip("/") + path, data=data, method=method,
                                     headers={"Content-Type": "application/json", **headers})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.status, json.loads(r.read() or b"null")
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            try:
                return exc.code, json.loads(raw or b"null")
            except ValueError:
                return exc.code, {"error": raw[:200].decode(errors="replace")}
    return send


class ApiError(Exception):
    def __init__(self, status: int, body: Any):
        super().__init__(f"HTTP {status}: {str(body)[:200]}")
        self.status = status


class Api:
    def __init__(self, transport: Transport, passwords: dict[str, str]):
        self._send = transport
        self._passwords = passwords
        self._tokens: dict[str, str] = {}

    def _auth(self, user: str) -> dict[str, str]:
        if user not in self._tokens:
            status, body = self._send("POST", "/auth/login", {"user_id": user, "password": self._passwords[user]}, {})
            if status != 200:
                raise ApiError(status, body)
            self._tokens[user] = body["access_token"]
        return {"Authorization": f"Bearer {self._tokens[user]}"}

    def get(self, user: str, path: str) -> Any:
        status, body = self._send("GET", path, None, self._auth(user))
        if status != 200:
            raise ApiError(status, body)
        return body

    def post(self, user: str, path: str, body: Any) -> Any:
        headers = {**self._auth(user), "Idempotency-Key": f"eval-{uuid.uuid4().hex}"}
        status, out = self._send("POST", path, body, headers)
        if status not in (200, 201):
            raise ApiError(status, out)
        return out

    def incidents(self, user: str) -> list[dict[str, Any]]:
        out, offset = [], 0
        while True:
            page = self.get(user, f"/incidents?status=all&limit=200&offset={offset}")
            out += page["items"]
            offset += len(page["items"])
            if not page["items"] or offset >= page["total"]:
                return out

    def ask(self, user: str, scope_type: str, scope_id: str, question: str) -> dict[str, Any]:
        session = self.post(user, "/copilot/sessions", {"scope_type": scope_type, "scope_id": scope_id})
        return self.post(user, f"/copilot/sessions/{session['session_id']}/messages", {"message": question})

    def context(self, user: str, out: dict[str, Any]) -> list[dict[str, Any]]:
        """その答えのときに LLM へ渡したツールの結果。"""
        history = self.get(user, f"/copilot/sessions/{out['session_id']}?context=true")
        return next((m.get("context") or [] for m in history["messages"] if m["message_id"] == out["message_id"]), [])

    def explain(self, user: str, sub_token: str, question: str, date_from: str | None, date_to: str | None):
        body = {"question": question, "date_from": date_from, "date_to": date_to}
        return self.post(user, f"/subscribers/{sub_token}/explain", {k: v for k, v in body.items() if v})
