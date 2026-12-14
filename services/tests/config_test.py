"""設定: OpenAI の API キーの読み方(直接、Key Vault、どちらも無い)。"""
from __future__ import annotations

import logging

import azure.keyvault.secrets as kv

from racopilot.config import Settings


class _Secret:
    def __init__(self, value):
        self.value = value


def _client(value=None, error=None):
    class FakeClient:
        def __init__(self, url, credential):
            assert url == "https://kv.example"

        def get_secret(self, name):
            assert name == "openai-api-key"
            if error:
                raise error
            return _Secret(value)
    return FakeClient


def test_openai_key_from_env_wins_and_key_vault_is_not_asked(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "direct")
    monkeypatch.setenv("KEY_VAULT_URL", "https://kv.example")
    monkeypatch.setattr(kv, "SecretClient", _client(error=AssertionError("asked")))
    assert Settings.from_env().openai_api_key == "direct"


def test_openai_key_from_key_vault(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("KEY_VAULT_URL", "https://kv.example")
    monkeypatch.setattr(kv, "SecretClient", _client(value="from-vault"))
    assert Settings.from_env().openai_api_key == "from-vault"


def test_no_key_anywhere_means_degraded_and_the_reason_is_logged_without_the_value(monkeypatch, caplog):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("KEY_VAULT_URL", raising=False)
    assert Settings.from_env().openai_api_key is None

    monkeypatch.setenv("KEY_VAULT_URL", "https://kv.example")
    monkeypatch.setattr(kv, "SecretClient", _client(error=PermissionError("secret-value-xyz")))
    with caplog.at_level(logging.WARNING):
        assert Settings.from_env().openai_api_key is None
    assert "PermissionError" in caplog.text and "secret-value-xyz" not in caplog.text
