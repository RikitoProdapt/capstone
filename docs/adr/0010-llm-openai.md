# ADR 0010: The copilot's LLM is OpenAI's GPT, called directly with an API key

_Japanese version below: [日本語](#japanese)_

Status: Accepted (2026-12-15)

## Context
The copilot agents ([ADR 0013](0013-two-agents.md)) call tools and cite evidence; the LLM needs tool calling, instructed citation and answers within 8 s (P95). Only masked text, checked server-side, is sent. It is called from the staging Azure VM (the region), CI (the ai-quality gate) and development.

## Options
1. Claude via Anthropic's API (the initial implementation).
2. GPT via Azure OpenAI: managed identity, no stored key, processing within India's Data Zone.
3. GPT via OpenAI's API with an API key.

## Decision
Option 3, using the Responses API. Candidate models `gpt-6.1-sol` (default), `gpt-6.1-terra`, `gpt-6-luna` are chosen by the AI quality evaluation (correctness, citation faithfulness, time, cost); the model is configurable per agent.

Why: on 2026-12-14 this subscription's GPT-6 quota was 0 in every region and the region had no GPT-6 deployments, so option 2 meant waiting on a quota request. Chat Completions cannot combine tools and reasoning depth for this model; Responses can. Nothing is stored at OpenAI (`store=False`); the encrypted reasoning trace is passed back each turn. The conversation format is LLM-neutral (`copilot/llm.py`), so switching changes only that interface.

## Trade-offs
- Processing is not confined to India: masked text leaves the operator's Azure (no plaintext subscriber data). Production moves to option 2.
- One more secret. The key is in Azure Key Vault, read at startup by `api` via the VM's managed identity ([deploy/azure/README.md](../../deploy/azure/README.md)); never on disk or in the repo. Rotation: an administrator updates it in the portal, then `api` is recreated. Option 2 removes the key.
- Prices come from a third-party compilation (2026-11), not yet checked against OpenAI's pricing page.

---

<a id="japanese"></a>

# ADR 0010: copilot の LLM は OpenAI の GPT を、API キーで直接呼ぶ

状態: 採用(2026-12-15)

## 背景
copilot のエージェント([ADR 0013](0013-two-agents.md))はツールを呼び、根拠を引いて答える。LLM に要るのは、ツールの呼び出し、指示どおりの引用、8 秒以内(P95)の応答である。送るのはサーバー側で確かめたマスク済みの文だけである。呼び出し元は検証用の Azure の VM(the region)、CI(ai-quality の関門)、開発環境である。

## 選択肢
1. Anthropic の API で Claude を呼ぶ(最初の実装)。
2. Azure OpenAI で GPT を呼ぶ。managed identity で鍵を置かずに済み、処理をインドの Data Zone に収められる。
3. OpenAI の API で GPT を API キーで直接呼ぶ。

## 決定
3 を採り、Responses API を使う。候補のモデル `gpt-6.1-sol`(既定)、`gpt-6.1-terra`、`gpt-6-luna` は AI の品質評価(正しさ、引用の忠実さ、時間、費用)で選ぶ。モデルはエージェントごとに設定で替えられる。

理由:2026-12-14 の時点で、このサブスクリプションの GPT-6 の枠はどの地域でも 0 で、the region には GPT-6 の配置そのものが無く、2 は枠の申請を待つことになった。このモデルは Chat Completions ではツールと推論の深さを同時に使えず、Responses なら使える。OpenAI 側には会話を残さず(`store=False`)、暗号化された推論の跡を毎回送り返す。会話の形は LLM に依らない(`copilot/llm.py`)ので、替える時はその境目だけ直せばよい。

## 引き換え
- 処理をインドの中に収められない。マスク済みの文は事業者の Azure の外に出る(加入者の平文は出ない)。本番では 2 に移る。
- 秘密が1つ増える。キーは Azure Key Vault に置き、VM の managed identity で `api` が起動時に読む([deploy/azure/README.md](../../deploy/azure/README.md))。ディスクにもリポジトリにも置かない。替える時は管理者がポータルで更新し、`api` を作り直す。2 に移ればキーは無くなる。
- 価格は第三者のまとめ(2026-11)から入れた。OpenAI の価格のページとはまだ照合していない。
