# ADR 0015: Run the copilot's tool loop in our own code, without an agent framework

_Japanese version below: [日本語](#japanese)_

Status: Accepted. Written down on 2026-12-17; in place since the first copilot implementation.

## Context
The copilot agents ([ADR 0013](0013-two-agents.md)) answer through several tool rounds and must cite retrieved evidence. Around every LLM call, controls must run without fail: the leakage guard ([ADR 0016](0016-llm-guard-and-injection.md)), role checks and audit on every tool call, citation checks, and fall-back when the LLM is down. Cost and latency are recorded per call, and the provider may change ([ADR 0010](0010-llm-openai.md)).

## Options
1. An agent framework (LangGraph, LangChain agents).
2. A provider's agent SDK (OpenAI Agents SDK).
3. Our own loop on the Responses API behind a small provider-neutral interface.

## Decision
Option 3.
- `copilot/llm.py` defines `create(system, messages, tools)`; `OpenAILLM` implements it (`store=False`, encrypted reasoning passed back, parallel tool calls, 30 s timeout `COPILOT_TIMEOUT_S`, one retry). Provider errors become `LLMUnavailable`.
- `copilot/engine.py` runs the opening tools for the case, then each round: guard the whole message list, call the LLM, guard the reply, run tools under the caller's permissions (tools not given to the agent are refused). Limits: 8 rounds, 32 tool calls, 90 s per turn.
- Citation failure: one rewrite; then billing inquiry re-answers with the stronger model; otherwise a degraded answer from the records (`copilot/degraded.py`).
- Every call is written to `llm_call` (tokens, cost, latency, outcome). Conversations over 12 messages fold older turns into a summary.

Why: the controls run at fixed points as plain code, tested with a scripted fake LLM; in a framework they would be hooks whose order depends on its internals and version. The loop is small (`engine.py` about 520 lines with persistence and audit), and framework features (graph state, hand-offs, memory) are unneeded since the entry point picks the agent. Switching providers touches only `llm.py`. Fewer dependencies in the session-holding process means less to review and patch.

## Trade-offs
- We maintain the loop, retry, fall-back and provider adapter; new provider features need code here.
- No ready-made tracing UI or evaluation harness; we use our own spans and evaluation set (`racopilot.evalset`).
- Multi-agent hand-offs, if needed later, must be built or a framework adopted.

---

<a id="japanese"></a>

# ADR 0015: copilot のツールの往復は、エージェントのフレームワークを使わず自前のコードで回す

状態: 採用。書き起こしたのは 2026-12-17 で、copilot の最初の実装からの決定。

## 背景
copilot のエージェント([ADR 0013](0013-two-agents.md))は、ツールを何回か呼んで答え、取ってきた根拠を引かなければならない。LLM を呼ぶたびに、必ず通す決まりがある。漏れの検査([ADR 0016](0016-llm-guard-and-injection.md))、ツールを呼ぶたびの役割の確かめと監査、引用の確かめ、LLM が止まった時の代わりの答えである。費用と時間は呼び出しごとに記録し、LLM の提供元は替わりうる([ADR 0010](0010-llm-openai.md))。

## 選択肢
1. エージェントのフレームワーク(LangGraph、LangChain のエージェント)。
2. 提供元のエージェント SDK(OpenAI Agents SDK)。
3. 提供元に依らない小さな境目の後ろで、Responses API の上に自前の往復を書く。

## 決定
3 を採る。
- `copilot/llm.py` が `create(system, messages, tools)` を決め、`OpenAILLM` が実装する(`store=False`、暗号化された推論を送り返す、ツールの並行呼び出し、タイムアウト 30 秒 `COPILOT_TIMEOUT_S`、再試行1回)。提供元のエラーは `LLMUnavailable` にする。
- `copilot/engine.py` は案件の最初のツールを先に動かし、各回で、会話全体を検査し、LLM を呼び、返りを検査し、呼んだ人の権限でツールを動かす(そのエージェントに渡していないツールは断る)。上限は 8 回、ツール 32 回、1ターン 90 秒。
- 引用が落ちたら、1回書き直させる。次は請求の問い合わせが強いモデルで答え直す。それ以外は記録から作る質の落ちた答え(`copilot/degraded.py`)にする。
- 呼び出しはすべて `llm_call` に書く(トークン、費用、時間、結果)。12 通を超えた会話は、古い分を要約に畳む。

理由:決まりは決まった場所で動くふつうのコードになり、台本どおりに答える偽の LLM で試験できる。フレームワークでは、順番が中身や版に依るフックになる。往復は小さく(`engine.py` は保存と監査を含めて約 520 行)、フレームワークの機能(グラフの状態、受け渡し、記憶)は要らない。エージェントは入り口で決まるからである。提供元を替える時は `llm.py` だけ直せばよい。セッションを持つプロセスの依存が少ないほど、見直しと修正が減る。

## 引き換え
- 往復、再試行、代わりの答え、提供元の差し込みは自分で保守する。提供元の新しい機能にはここでコードが要る。
- 出来合いの追跡画面や評価の仕組みは無い。自前の span と評価の問い(`racopilot.evalset`)を使う。
- 後でエージェント同士の受け渡しが要れば、作るか、その時にフレームワークを入れる。
