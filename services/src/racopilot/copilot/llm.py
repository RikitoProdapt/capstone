"""LLM の呼び出し。copilot の本体は、このインターフェース(`create`)だけを使う。テストではスクリプトどおりに返すフェイクを差し込む。

LLM は OpenAI の GPT(ADR 0010)を Responses API で呼ぶ。鍵は `OPENAI_API_KEY`(か、その中身を書いたファイル)で渡す。
モデルは `COPILOT_MODEL`(既定は DEFAULT_MODEL)、考える深さは `COPILOT_EFFORT`。
OpenAI の側に会話を残さない(`store=False`)。ツールを挟んで考えを続けるため、暗号化された考えの跡を受け取り、次の要求で返す。

copilot の本体と、このインターフェースのあいだの会話の形(どの LLM にも依らない):
- 送る: `system` は文の塊のリスト `[{"type": "text", "text": ...}]`。`messages` は
  `{"role": "user" | "assistant", "content": [塊...]}` のリスト。塊は
  `{"type": "text", "text"}`、`{"type": "tool_use", "id", "name", "input"}`(assistant)、
  `{"type": "reasoning", "input"}`(assistant。LLM が返した考えの跡。中身は読まずにそのまま返す)、
  `{"type": "tool_result", "tool_use_id", "content", "is_error"?}`(user)。
  `tools` は `{"name", "description", "strict", "input_schema"}` のリスト。
- 返す: `Reply`。`content` は text・tool_use・reasoning の塊、`stop_reason` は
  `end_turn` / `tool_use` / `max_tokens` / `refusal`、`usage` は `RawUsage`。

ここに来る文は、呼ぶ前に `OutboundGuard` の検査を通っている。失敗は LLMUnavailable にまとめる。
呼んだ側は縮退モードに切り替える。
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Any, Protocol

MAX_OUTPUT_TOKENS = 16000
DEFAULT_MODEL = "gpt-6.1-sol"

# 100万トークンあたりの米ドル (入力, キャッシュから読んだ入力, 出力)。入力が 272K トークン以下の通常の値。
# 出典は第三者の価格の集計(2026-11、OpenAI の価格のページとの照合はまだ)。
# 応答の `model`(日付の付いた版の名前のこともある)の頭で引く。モデルを変えるときはここも直す。
PRICES: dict[str, tuple[float, float, float]] = {
    "gpt-6.1-sol": (2.00, 0.10, 10.00),
    "gpt-6.1-terra": (1.00, 0.05, 5.00),
    "gpt-6-luna": (0.10, 0.01, 0.50),
}


class LLMUnavailable(Exception):
    """LLM を使えない(障害、時間切れ、制限、設定の誤り)。`kind` は記録用の短い語。"""

    def __init__(self, kind: str):
        super().__init__(kind)
        self.kind = kind


@dataclass
class Block:
    type: str                      # text / tool_use / reasoning
    text: str = ""
    id: str = ""
    name: str = ""
    input: Any = None


@dataclass
class RawUsage:
    input_tokens: int = 0          # キャッシュから読んだ分を含む
    cached_input_tokens: int = 0
    output_tokens: int = 0


@dataclass
class Reply:
    content: list[Block]
    stop_reason: str
    model: str
    usage: RawUsage = field(default_factory=RawUsage)


class LLMClient(Protocol):
    model: str

    def create(self, *, system: list[dict[str, Any]], messages: list[dict[str, Any]],
               tools: list[dict[str, Any]]) -> Any:
        """`Reply` と同じ形(content, stop_reason, usage, model)を返す。"""


@dataclass(frozen=True)
class Usage:
    input_tokens: int
    output_tokens: int
    cost_usd: float


def _price(model: str) -> tuple[float, float, float] | None:
    for prefix in sorted(PRICES, key=len, reverse=True):
        if model.startswith(prefix):
            return PRICES[prefix]
    return None


def usage_of(response: Any, default_model: str) -> Usage:
    """応答からトークン数と費用を出す。費用は公開価格からの計算で、請求額そのものではない。
    価格の分からないモデルは 0 にする。"""
    u = getattr(response, "usage", None)
    total_in = int(getattr(u, "input_tokens", 0) or 0)
    cached = min(int(getattr(u, "cached_input_tokens", 0) or 0), total_in)
    out = int(getattr(u, "output_tokens", 0) or 0)
    price = _price(getattr(response, "model", None) or default_model) or _price(default_model)
    if price is None:
        return Usage(total_in, out, 0.0)
    p_in, p_cached, p_out = price
    cost = ((total_in - cached) * p_in + cached * p_cached + out * p_out) / 1_000_000
    return Usage(total_in, out, round(cost, 5))


# --- 会話の形 ⇄ Responses API ---

def _get(block: Any, key: str, default: Any = None) -> Any:
    return block.get(key, default) if isinstance(block, dict) else getattr(block, key, default)


def to_input(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for m in messages:
        texts: list[str] = []
        for b in m["content"]:
            kind = _get(b, "type")
            if kind == "text":
                texts.append(_get(b, "text", ""))
            elif kind == "reasoning":
                items.append(_get(b, "input"))
            elif kind == "tool_use":
                items.append({"type": "function_call", "call_id": _get(b, "id"), "name": _get(b, "name"),
                              "arguments": json.dumps(_get(b, "input") or {}, ensure_ascii=False)})
            elif kind == "tool_result":
                items.append({"type": "function_call_output", "call_id": _get(b, "tool_use_id"),
                              "output": _get(b, "content", "")})
        if texts:
            items.append({"role": m["role"], "content": "\n\n".join(texts)})
    return items


def to_tools(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{"type": "function", "name": t["name"], "description": t["description"],
             "parameters": t["input_schema"], "strict": bool(t.get("strict"))} for t in tools]


def from_response(response: Any) -> Reply:
    content: list[Block] = []
    refused = False
    for item in response.output or []:
        kind = item.type
        if kind == "reasoning":
            content.append(Block("reasoning", input=item.model_dump(exclude_none=True)))
        elif kind == "function_call":
            try:
                args = json.loads(item.arguments or "{}")
            except ValueError:
                args = item.arguments          # ツールの側で入力の誤りとして返す
            content.append(Block("tool_use", id=item.call_id, name=item.name, input=args))
        elif kind == "message":
            for part in item.content or []:
                if part.type == "output_text" and part.text:
                    content.append(Block("text", text=part.text))
                elif part.type == "refusal":
                    refused = True
                    content.append(Block("text", text=part.refusal))
    incomplete = getattr(getattr(response, "incomplete_details", None), "reason", None)
    if refused or incomplete == "content_filter":
        stop = "refusal"
    elif any(b.type == "tool_use" for b in content):
        stop = "tool_use"
    elif incomplete == "max_output_tokens":
        stop = "max_tokens"
    else:
        stop = "end_turn"
    u = response.usage
    usage = RawUsage() if u is None else RawUsage(
        int(u.input_tokens or 0), int(getattr(getattr(u, "input_tokens_details", None), "cached_tokens", 0) or 0),
        int(u.output_tokens or 0))
    return Reply(content, stop, response.model, usage)


class OpenAILLM:
    """本物。鍵は設定から渡された値を使う(コードにも設定ファイルにも書かない)。"""

    def __init__(self, api_key: str, model: str | None = None, effort: str | None = None,
                 timeout: float | None = None):
        import openai

        self._openai = openai
        self.model = model or os.environ.get("COPILOT_MODEL") or DEFAULT_MODEL
        self._effort = effort or os.environ.get("COPILOT_EFFORT") or "low"
        # 1回の呼び出しの時間切れ。SDK が1回だけやり直す
        self._client = openai.OpenAI(api_key=api_key, max_retries=1,
                                     timeout=timeout or float(os.environ.get("COPILOT_TIMEOUT_S", "30")))

    def create(self, *, system: list[dict[str, Any]], messages: list[dict[str, Any]],
               tools: list[dict[str, Any]]) -> Reply:
        o = self._openai
        try:
            response = self._client.responses.create(
                model=self.model,
                instructions="\n\n".join(b["text"] for b in system),
                input=to_input(messages),
                tools=to_tools(tools),
                parallel_tool_calls=True,
                reasoning={"effort": self._effort},
                max_output_tokens=MAX_OUTPUT_TOKENS,
                store=False,
                include=["reasoning.encrypted_content"],
            )
        except o.APITimeoutError:
            raise LLMUnavailable("timeout") from None
        except o.APIConnectionError:
            raise LLMUnavailable("connection") from None
        except o.RateLimitError:
            raise LLMUnavailable("rate_limited") from None
        except o.AuthenticationError:
            raise LLMUnavailable("auth") from None
        except o.PermissionDeniedError:
            raise LLMUnavailable("permission") from None
        except o.BadRequestError:
            raise LLMUnavailable("bad_request") from None      # こちらの組み立ての誤りか、内容の検査。記録して縮退する
        except o.APIStatusError as exc:
            raise LLMUnavailable(f"http_{exc.status_code}") from None
        return from_response(response)


def from_settings(api_key: str | None) -> LLMClient | None:
    """鍵が無ければ None(copilot は縮退モードで動く)。"""
    return OpenAILLM(api_key) if api_key else None
