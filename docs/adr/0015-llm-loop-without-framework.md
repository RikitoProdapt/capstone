# ADR 0015: Run the copilot's tool loop in our own code, without an agent framework

_Japanese version below: [日本語](#japanese)_

Status: Accepted. Written down on 2026-12-17; the decision has been in place since the first copilot implementation.

## Context
The copilot agents (ADR 0013) answer by calling tools in several rounds and must give answers that cite retrieved evidence. Around each LLM call the operator needs controls that cannot be skipped: no clear identifier may go to or come back from the external LLM (ADR 0016), every tool call must be checked against the caller's role and audited, every citation must resolve to evidence actually retrieved, and when the LLM is unavailable the answer must fall back to one built from the records. Cost and latency must be recorded per call, and the LLM provider may change (ADR 0010).

## Options
1. An agent framework such as LangGraph or LangChain agents.
2. A provider's agent SDK, such as the OpenAI Agents SDK.
3. Our own loop on the OpenAI Responses API, behind a small provider-neutral interface.

## Decision
We adopt option 3.
- `copilot/llm.py` defines the interface (`create(system, messages, tools)` returning text, tool calls and reasoning blocks, a stop reason and usage). `OpenAILLM` implements it on the Responses API with `store=False`, returning the encrypted reasoning trace with the next request, `parallel_tool_calls=True`, a 30-second timeout per call (`COPILOT_TIMEOUT_S`) and one SDK retry. All provider errors become `LLMUnavailable`.
- `copilot/engine.py` runs the loop. Before the first call the server runs the opening tools for the case (incident status, or usage summary and recharge history) and puts their results in the conversation. Each round: scan the whole message list with the outbound guard, call the LLM, scan the reply, run the requested tools under the caller's permissions (a tool not given to that agent is refused), and continue. Limits: 8 tool rounds, 32 tool calls, 90 seconds per turn.
- When the model gives a final answer, the server checks its citations. On the first failure the model is told what is wrong and asked once to rewrite; on a second failure the billing inquiry agent answers again from the start with the stronger model; otherwise the server returns a degraded answer built from the records (`copilot/degraded.py`).
- Each LLM call is traced and written to `llm_call` (tokens, cost, latency, outcome). Older turns are folded into a summary once a conversation exceeds 12 messages.

## Rationale
- The controls above must run at fixed points in every round. In our own loop they are plain code in one place and are covered by tests with a scripted fake LLM. With a framework they would be callbacks or hooks whose order and coverage depend on the framework's internals and version.
- The loop is small (`engine.py` is about 520 lines including persistence and auditing). The features a framework adds (graph state, hand-offs between agents, memory stores) are not needed: the agent is chosen by the screen's entry point, not by another agent (ADR 0013).
- The provider-neutral message format means only `llm.py` changes when the LLM changes; the first implementation used a different provider and was switched in this way (ADR 0010).
- Fewer dependencies in the process that holds the caller's session reduces what has to be reviewed and patched.

## Trade-offs
- We maintain the loop, the retry and fall-back logic and the provider adapter ourselves. New provider features (for example new tool types) need code here.
- There is no ready-made tracing UI or evaluation harness from a framework; tracing uses the project's own spans and the evaluation set is our own (`racopilot.evalset`).
- If multi-agent hand-offs are needed later, they would have to be built or a framework adopted then.

---

<a id="japanese"></a>

# ADR 0015: copilot のツールの往復は、エージェントのフレームワークを使わず自前のコードで回す

状態: 採用。書き起こしたのは 2026-12-17 で、決定は copilot の最初の実装からのもの。

## 背景
copilot のエージェント(ADR 0013)は、ツールを何往復か呼んで答え、取った根拠を引用した答えを返す必要がある。事業者は、LLM の呼び出しのまわりに、飛ばせない決まりを求める。外の LLM へ平文の識別子を出さない・受け取らない(ADR 0016)、ツールの呼び出しはすべて呼んだ人の役割で確かめて監査に残す、引用はすべて実際に取った根拠に解決できる、LLM が使えない時は記録から組み立てた答えに切り替える、である。呼び出しごとに費用と時間を記録し、LLM の事業者は替わりうる(ADR 0010)。

## 選択肢
1. LangGraph や LangChain のエージェントのようなフレームワーク。
2. 事業者のエージェント SDK(OpenAI Agents SDK など)。
3. OpenAI の Responses API の上に、自前の往復を書く。間に、事業者に依らない小さなインターフェースを置く。

## 決定
3 を採る。
- `copilot/llm.py` がインターフェースを決める(`create(system, messages, tools)` が、文・ツールの呼び出し・考えの跡の塊、止まった理由、使った量を返す)。`OpenAILLM` がそれを Responses API で実装する。`store=False` で、暗号化された考えの跡を次の要求で返す。`parallel_tool_calls=True`、1回の呼び出しの時間切れは 30 秒(`COPILOT_TIMEOUT_S`)で、SDK が1回だけやり直す。事業者側の失敗はすべて `LLMUnavailable` にまとめる。
- `copilot/engine.py` が往復を回す。最初の呼び出しの前に、サーバが案件の開始のツール(インシデントの状況、または利用の集計とチャージの履歴)を動かし、結果を会話に置く。1往復ごとに、送る会話全体を出口の検査で見て、LLM を呼び、返りを検査し、頼まれたツールを呼んだ人の権限で動かし(そのエージェントに渡していないツールは断る)、続ける。上限は、ツールの往復 8 回、ツールの呼び出し 32 回、1回の発言で 90 秒。
- モデルが答えを出したら、サーバが引用を確かめる。1回目に落ちたら、何が悪いかを伝えて1回だけ書き直させる。2回目に落ちたら、請求の問い合わせのエージェントは強いモデルで最初から答え直す。それ以外は、記録から組み立てた縮退の答え(`copilot/degraded.py`)を返す。
- LLM の呼び出しは1回ごとに追跡に残し、`llm_call` に書く(トークン、費用、時間、結果)。会話が 12 発言を超えたら、古い発言を要約に畳む。

## 理由
- 上の決まりは、毎往復の決まった場所で動く必要がある。自前の往復なら、1か所の普通のコードで、台本どおりに返すフェイクの LLM を使った試験で確かめられる。フレームワークでは、コールバックやフックになり、順番と抜けの無さがフレームワークの中身と版に左右される。
- 往復は小さい(`engine.py` は保存と監査を含めて約 520 行)。フレームワークが足すもの(グラフの状態、エージェント間の引き継ぎ、記憶の保管)は要らない。エージェントは画面の入り口で決まり、別のエージェントが選ぶのではない(ADR 0013)。
- 事業者に依らない会話の形にしてあるので、LLM を替える時に直すのは `llm.py` だけである。最初の実装は別の事業者の LLM で、この形で切り替えた(ADR 0010)。
- 呼んだ人のセッションを持つプロセスの依存が少ないほど、見直しと修正の対象が減る。

## 引き換え
- 往復、やり直しと縮退の切り替え、事業者向けの変換を自分で保守する。事業者の新しい機能(新しい種類のツールなど)は、ここにコードが要る。
- フレームワークが持つ出来合いの追跡の画面や評価の仕組みは無い。追跡は自前の span で、評価の問いも自前(`racopilot.evalset`)である。
- 後でエージェント間の引き継ぎが要るなら、その時に作るか、フレームワークを入れることになる。
