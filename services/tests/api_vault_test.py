"""公開 API → 保管庫のサービス(HTTP)。API は保管庫のデータベースも鍵も持たない構成。

保管庫のサービス(`racopilot.vault.app`)は実物で、空いているポートで uvicorn を別スレッドで動かす
(本物のソケット越し)。保管庫のデータベースは PostgreSQL の実物。
"""
from __future__ import annotations

import dataclasses
import json
import logging
import socket
import threading
import time

import httpx
import pytest
import uvicorn

from api_support import MASKER, MSISDN_7A, S3A, S7A, env, make_env  # noqa: F401
from racopilot.api.app import create_app
from racopilot.search import open_search
from racopilot.vault.app import create_app as create_vault_app
from racopilot.vault.client import VaultClient, VaultUnavailable

SERVICE_TOKEN = "svc-token-for-tests-0123456789"
BODY = {"token": S7A, "reason": "customer callback for dispute C-100"}


class VaultServer:
    def __init__(self, vault):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.url = f"http://127.0.0.1:{self.port}"
        self._server = uvicorn.Server(uvicorn.Config(create_vault_app(vault, SERVICE_TOKEN), host="127.0.0.1",
                                                     port=self.port, log_level="warning", access_log=False))
        self._thread = threading.Thread(target=self._server.run, daemon=True)

    def start(self) -> "VaultServer":
        self._thread.start()
        deadline = time.monotonic() + 20
        while not self._server.started:
            assert time.monotonic() < deadline, "保管庫のサービスが起きなかった"
            time.sleep(0.05)
        return self

    def stop(self) -> None:
        self._server.should_exit = True
        self._thread.join(15)


@pytest.fixture
def vault_server(env):
    server = VaultServer(env.vault).start()
    yield server
    server.stop()


def _use(env, client: VaultClient) -> None:
    env.app.state.deps.vault = client       # API からは、HTTP の口だけが見える


def test_api_vault_unmask_through_the_vault_service(env, vault_server, caplog):
    calls = []
    http = httpx.Client(timeout=5, event_hooks={"request": [lambda r: calls.append(r.url.path)]})
    _use(env, VaultClient(vault_server.url, SERVICE_TOKEN, http=http))
    caplog.set_level(logging.DEBUG)

    # 権限の確認は API が、保管庫を呼ぶ前に行う
    for user in ("analyst1", "care07"):
        assert env.post(user, "/unmask", BODY).status_code == 403
    assert env.post("care07u", "/unmask", {"token": S3A, "reason": "customer callback"}).status_code == 403
    assert calls == []                                        # 保管庫には1回も届いていない
    assert len(env.audit("unmask", "denied")) == 3

    r = env.post("care07u", "/unmask", BODY)
    assert r.status_code == 200 and r.json() == {"token": S7A, "kind": "msisdn", "value": MSISDN_7A}
    assert calls == ["/unmask"]
    ok = env.audit("unmask", "allowed", "care07u")
    assert len(ok) == 1 and ok[0]["object_id"] == S7A

    unknown = MASKER.msisdn("9820099999")
    assert env.post("fraud1", "/unmask", {"token": unknown, "reason": "fraud case review"}).status_code == 404
    # 平文は、応答の本文のほかには残らない(置き場にも、ログにも)
    assert MSISDN_7A not in env.everything_stored()
    assert MSISDN_7A not in caplog.text and SERVICE_TOKEN not in caplog.text


def test_api_vault_service_refuses_wrong_service_token(env, vault_server):
    # 保管庫に直接、違う資格情報で頼む → 断られ、値は返らない
    for headers in ({}, {"Authorization": "Bearer wrong-token-0123456789"}, {"Authorization": SERVICE_TOKEN}):
        r = httpx.post(f"{vault_server.url}/unmask", json={"token": S7A}, headers=headers, timeout=5)
        assert r.status_code == 401 and MSISDN_7A not in r.text
    ok = httpx.post(f"{vault_server.url}/unmask", json={"token": S7A},
                    headers={"Authorization": f"Bearer {SERVICE_TOKEN}"}, timeout=5)
    assert ok.status_code == 200 and ok.json()["value"] == MSISDN_7A

    # API が違う資格情報を持っている場合: 値は返らず、503。試みは監査記録に残る
    _use(env, VaultClient(vault_server.url, "wrong-token-0123456789"))
    r = env.post("care07u", "/unmask", BODY)
    assert r.status_code == 503 and r.json()["error"]["code"] == "vault_unavailable" and MSISDN_7A not in r.text
    row = env.audit("unmask", "error", "care07u")[-1]
    assert row["detail"]["result"] == "vault_unavailable" and row["detail"]["kind"] == "refused"
    assert row["object_id"] == S7A and "wrong-token" not in json.dumps(row["detail"])
    assert env.audit("unmask", "allowed") == []


def test_api_vault_down_returns_503_and_audits(env, vault_server, caplog):
    _use(env, VaultClient(vault_server.url, SERVICE_TOKEN, timeout=2.0))
    assert env.post("care07u", "/unmask", BODY).status_code == 200
    vault_server.stop()

    caplog.set_level(logging.DEBUG)
    r = env.post("care07u", "/unmask", BODY)
    assert r.status_code == 503 and r.json()["error"]["code"] == "vault_unavailable"
    assert len(r.json()["error"]["trace_id"]) == 32 and MSISDN_7A not in r.text
    row = env.audit("unmask", "error", "care07u")[-1]
    assert row["detail"]["kind"] in ("connection", "timeout") and row["detail"]["reason"] == BODY["reason"]
    assert MSISDN_7A not in caplog.text and SERVICE_TOKEN not in caplog.text
    # 保管庫が止まっていても、ほかの API は動く
    assert env.get("analyst1", "/incidents").status_code == 200
    # 例外の文にも、トークンや資格情報は入らない
    with pytest.raises(VaultUnavailable) as err:
        env.app.state.deps.vault.unmask(S7A)
    assert S7A not in str(err.value) and SERVICE_TOKEN not in str(err.value)
    assert SERVICE_TOKEN not in repr(env.app.state.deps.vault)


def test_api_vault_url_makes_api_use_http_client_and_no_inline_executor(env, vault_server, tmp_path, caplog):
    token_file = tmp_path / "vault-service.token"
    token_file.write_text(SERVICE_TOKEN + "\n", encoding="utf-8")
    search = open_search(env.pg_dsn, None)
    caplog.set_level(logging.INFO, logger="racopilot.api")

    # コンテナの構成: VAULT_URL だけ。保管庫の接続先と鍵は渡さない。OCS_URL があっても、実行は API の中で動かさない
    remote = dataclasses.replace(env.settings, vault_url=vault_server.url, vault_service_token_file=str(token_file),
                                 vault_pg_dsn=None, vault_key_file=None, ocs_url="http://127.0.0.1:9")
    app = create_app(remote, analytics=env.analytics, search=search)
    try:
        deps = app.state.deps
        assert isinstance(deps.vault, VaultClient) and deps.executor is None
        assert deps.vault.unmask(S7A)["value"] == MSISDN_7A
        assert sum("別プロセスの executor" in m for m in caplog.messages) == 1
    finally:
        app.state.deps.pool.close()

    # VAULT_URL が無く、保管庫の接続先も鍵も無ければ、保管庫なし(/unmask は 503)
    none = dataclasses.replace(env.settings, vault_pg_dsn=None, vault_key_file=None)
    app = create_app(none, analytics=env.analytics, search=search)
    try:
        assert app.state.deps.vault is None and app.state.deps.executor is None
    finally:
        app.state.deps.pool.close()
    with pytest.raises(RuntimeError):       # VAULT_URL があるのに資格情報のファイルが無ければ、起動しない
        create_app(dataclasses.replace(remote, vault_service_token_file=None), analytics=env.analytics, search=search)


def test_api_health_is_open_and_returns_nothing_else(env):
    r = env.client.get("/health")
    assert r.status_code == 200 and r.json() == {"status": "ok"}
