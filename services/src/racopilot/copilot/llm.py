"""Claude API の呼び出し。copilot の本体は、この口(`create`)だけを使う。テストでは台本どおりに返す偽物を差し込む。

- モデルは Claude Opus 5.5(`claude-opus-5-5`)。考える深さは `output_config.effort` で決める(このモデルの既定は medium)。
- 変わらない部分(system と道具の定義)にキャッシュの印を付ける。会話の続きは先頭からの一致でキャッシュされる。
- 安全上の理由でモデルが断ったとき(stop_reason = refusal)に備えて、サーバ側の代替(fallbacks)を付ける。
- 失敗は LLMUnavailable にまとめる。呼んだ側は縮退モードに切り替える。
- ここに来る文は、呼ぶ前に `OutboundGuard` の検査を通っている。
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Protocol

DEFAULT_MODEL = "claude-opus-5-5"
FALLBACK_BETA = "server-side-fallback-2026-07-01"
MAX_TOKENS = 16000

# 100万トークンあたりの米ドル (入力, 出力, キャッシュ読み出し)。キャッシュ書き込みは入力の 1.25 倍。
# Anthropic の公開価格(2026-11 時点)。モデルを変えるときはここも直す。
PRICES: dict[str, tuple[float, float, float]] = {
    "claude-opus-5-5": (4.00, 20.00, 0.20),
    "claude-sonnet-5-5": (2.00, 10.00, 0.10),
    "claude-haiku-5-5": (0.10, 0.50, 0.01),
}
CACHE_WRITE_FACTOR = 1.25


class LLMUnavailable(Exception):
    """LLM を使えない(障害、時間切れ、制限、設定の誤り)。`kind` は記録用の短い語。"""

    def __init__(self, kind: str):
        super().__init__(kind)
        self.kind = kind


class LLMClient(Protocol):
    model: str

    def create(self, *, system: list[dict[str, Any]], messages: list[dict[str, Any]],
               tools: list[dict[str, Any]]) -> Any:
        """Messages API の応答と同じ形(content, stop_reason, usage, model)を返す。"""


@dataclass(frozen=True)
class Usage:
    input_tokens: int
    output_tokens: int
    cost_usd: float


def usage_of(response: Any, default_model: str) -> Usage:
    """応答からトークン数と費用を出す。費用は公開価格からの計算で、請求額そのものではない。"""
    u = getattr(response, "usage", None)
    fresh = int(getattr(u, "input_tokens", 0) or 0)
    written = int(getattr(u, "cache_creation_input_tokens", 0) or 0)
    read = int(getattr(u, "cache_read_input_tokens", 0) or 0)
    out = int(getattr(u, "output_tokens", 0) or 0)
    p_in, p_out, p_read = PRICES.get(getattr(response, "model", None) or default_model,
                                     PRICES.get(default_model, PRICES[DEFAULT_MODEL]))
    cost = (fresh * p_in + written * p_in * CACHE_WRITE_FACTOR + read * p_read + out * p_out) / 1_000_000
    return Usage(fresh + written + read, out, round(cost, 5))


class AnthropicLLM:
    """本物。鍵は環境変数から渡された値を使う(コードにも設定ファイルにも書かない)。"""

    def __init__(self, api_key: str, model: str | None = None, effort: str | None = None,
                 timeout: float | None = None):
        import anthropic

        self._anthropic = anthropic
        self.model = model or os.environ.get("COPILOT_MODEL") or DEFAULT_MODEL
        self._effort = effort or os.environ.get("COPILOT_EFFORT") or "medium"
        # 1回の呼び出しの時間切れ。SDK が1回だけやり直す
        self._client = anthropic.Anthropic(
            api_key=api_key, timeout=timeout or float(os.environ.get("COPILOT_TIMEOUT_S", "30")), max_retries=1)

    def create(self, *, system: list[dict[str, Any]], messages: list[dict[str, Any]],
               tools: list[dict[str, Any]]) -> Any:
        a = self._anthropic
        try:
            return self._client.beta.messages.create(
                model=self.model,
                max_tokens=MAX_TOKENS,
                system=system,
                tools=tools,
                messages=messages,
                output_config={"effort": self._effort},
                cache_control={"type": "ephemeral"},      # 会話の末尾までを自動でキャッシュの対象にする
                betas=[FALLBACK_BETA],
                fallbacks="default",
            )
        except a.APITimeoutError:
            raise LLMUnavailable("timeout") from None
        except a.APIConnectionError:
            raise LLMUnavailable("connection") from None
        except a.RateLimitError:
            raise LLMUnavailable("rate_limited") from None
        except a.AuthenticationError:
            raise LLMUnavailable("auth") from None
        except a.PermissionDeniedError:
            raise LLMUnavailable("permission") from None
        except a.BadRequestError:
            raise LLMUnavailable("bad_request") from None      # こちらの組み立ての誤り。記録して縮退する
        except a.APIStatusError as exc:
            raise LLMUnavailable(f"http_{exc.status_code}") from None


def from_settings(api_key: str | None) -> LLMClient | None:
    """鍵が無ければ None(copilot は縮退モードで動く)。"""
    return AnthropicLLM(api_key) if api_key else None
