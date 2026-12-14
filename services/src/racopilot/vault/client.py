"""保管庫のサービス(`racopilot.vault.app`)を HTTP で呼ぶクライアント。マスク済みの側(公開 API)が使う。

API のプロセスは、保管庫のデータベースの接続先も、暗号の鍵も持たない。持つのは、保管庫の URL と、
サービス用の資格情報だけ。権限(`unmask`)の確認と監査記録は、呼ぶ前に API が済ませる。

- ここにあるのは `unmask` だけ。`msisdns`(まとめて平文に戻す)は無い。それを使う executor は
  clear zone の側のプロセスで、保管庫を直接開く。
- 例外の文とログには、トークンも、平文も、資格情報も入れない(失敗の種類だけ)。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx


class VaultUnavailable(Exception):
    """保管庫に届かない、または保管庫が断った。`kind` は失敗の種類だけ(中身は持たない)。"""

    def __init__(self, kind: str):
        super().__init__(f"vault unavailable ({kind})")
        self.kind = kind


def read_service_token(path: str | None) -> str:
    if not path:
        raise RuntimeError("VAULT_SERVICE_TOKEN_FILE が設定されていない")
    value = Path(path).read_text(encoding="utf-8").strip()
    if len(value) < 16:
        raise RuntimeError("保管庫のサービス用の資格情報が短すぎる(16文字以上)")
    return value


class VaultClient:
    def __init__(self, base_url: str, service_token: str, *, timeout: float = 5.0,
                 http: httpx.Client | None = None):
        self._base = base_url.rstrip("/")
        self._auth = {"Authorization": f"Bearer {service_token}"}
        self._http = http or httpx.Client(timeout=httpx.Timeout(timeout, connect=min(timeout, 2.0)))

    def __repr__(self) -> str:          # 資格情報を表示に出さない
        return f"VaultClient({self._base})"

    def unmask(self, token: str) -> dict[str, Any] | None:
        """{"token", "kind", "clear", "value"}。保管庫に無いトークンは None。届かなければ VaultUnavailable。"""
        try:
            response = self._http.post(f"{self._base}/unmask", json={"token": token}, headers=self._auth)
        except httpx.TimeoutException:
            raise VaultUnavailable("timeout") from None
        except httpx.HTTPError:
            raise VaultUnavailable("connection") from None
        if response.status_code == 404:
            return None
        if response.status_code in (401, 403):
            raise VaultUnavailable("refused")           # サービス用の資格情報が違う
        if response.status_code != 200:
            raise VaultUnavailable(f"http_{response.status_code}")
        try:
            body = response.json()
        except ValueError:
            raise VaultUnavailable("bad_response") from None
        if not isinstance(body, dict) or "value" not in body:
            raise VaultUnavailable("bad_response")
        return body

    def close(self) -> None:
        self._http.close()
