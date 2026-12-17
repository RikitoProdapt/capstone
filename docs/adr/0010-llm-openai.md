# ADR 0010: The copilot's LLM is OpenAI's GPT, called directly with an API key

_Japanese version below: [日本語](#japanese)_

Status: Accepted (2026-12-15)

## Context
The copilot agents call tools and answer with citations to the evidence (ADR 0013; originally a single agent, ADR 0006). What the LLM needs is tool calling,
writing citations as instructed, and responses within 8 seconds (P95). Only masked text is passed to the LLM, and it is checked on the server side before being sent.
It is called from both the Azure VM acting as production (the region) and the cloud environment used for development. In the development environment, the key is kept in the environment's network secrets and attached at the network layer.

## Options
1. Call Claude through Anthropic's API (the initial implementation).
2. Call GPT through Azure OpenAI. The VM can call it with a managed identity, so no key needs to be stored. Processing can be confined within India's Data Zone.
3. Call GPT through OpenAI's API directly with an API key.

## Decision
We adopt option 3. The calls use the Responses API. The candidate models are `gpt-6.1-sol` (default), `gpt-6.1-terra`, and `gpt-6-luna`,
and the choice is made by comparing them in the AI quality evaluation (correctness, citation faithfulness, time, cost). The model can be changed in configuration (per agent since 2026-12-16; ADR 0013).

## Rationale
- With 2, as of 2026-12-14 this subscription's GPT-6 family quota was 0 in every region, so we would have had to wait for a quota request to be approved.
  the region has no GPT-6 family deployments at all. 3 lets us use the candidate models right away, with no request.
- With Chat Completions, this model cannot be given tools and reasoning depth at the same time. The Responses API supports both.
- No conversation is stored on the OpenAI side (`store=False`). To continue reasoning across tool calls, we receive the encrypted reasoning trace and send it back in the next request.
  The conversation format between the copilot core and the LLM interface does not depend on any particular LLM (`copilot/llm.py`). When switching LLMs,
  only the conversion inside this interface needs to change.

## Trade-offs
- Processing cannot be confined to India. Because only masked text is passed to the LLM, plaintext subscriber data does not leave,
  but the text does leave the operator's Azure. In production, we will move to 2 (Data Zone deployment).
- There is one more secret: the API key. The key is stored in Azure Key Vault, and `api` on the VM reads it at startup using the VM's managed identity
  (`deploy/azure/README.md`). It is not stored on disk or in the repository. Rotation is done by an administrator in the portal, after which `api` is recreated.
  In production, the LLM will be called directly with the managed identity of option 2, eliminating the key itself.
- Prices were entered from a third-party compilation (2026-11). They have not yet been checked against OpenAI's pricing page.

---

<a id="japanese"></a>

# ADR 0010: copilot の LLM は OpenAI の GPT を、API キーで直接呼ぶ

状態: 採用(2026-12-15)

## 背景
copilot のエージェントは、ツールを呼び、根拠の引用を付けて答える(ADR 0013。初めは1つのエージェントだった。ADR 0006)。LLM に要るのは、ツールの呼び出し、
指示に従った引用の書き方、8 秒以内(P95)の応答である。LLM に渡すのはマスク済みの文だけで、送る前にサーバ側で検査する。
本番役の Azure の VM(the region)と、開発のクラウドの環境の両方から呼ぶ。開発の環境では、鍵は環境のネットワークの秘密に置き、通信の段階で付く。

## 選択肢
1. Claude を Anthropic の API で呼ぶ(最初の実装)。
2. GPT を Azure OpenAI で呼ぶ。VM はマネージド ID で呼べ、鍵を置かずに済む。インドのデータ圏(Data Zone)の中で処理を限れる。
3. GPT を OpenAI の API で、API キーで直接呼ぶ。

## 決定
3 を採る。呼び方は Responses API。モデルは `gpt-6.1-sol`(既定)、`gpt-6.1-terra`、`gpt-6-luna` を候補とし、
AI 品質の評価(正しさ、引用の忠実さ、時間、費用)で比べて決める。モデルは設定で替えられる(2026-12-16 からエージェントごと。ADR 0013)。

## 理由
- 2 は、2026-12-14 時点でこのサブスクリプションの GPT-6 系の枠がどの地域も 0 で、枠の申請の承認を待つ必要があった。
  the region には GPT-6 系の配置自体が無い。3 は申請なしで、候補のモデルをすぐ使える。
- Chat Completions では、このモデルにツールと考える深さを同時に渡せない。Responses API はどちらも使える。
- OpenAI の側に会話を残さない(`store=False`)。ツールを挟んで考えを続けるため、暗号化された考えの跡を受け取って次の要求で返す。
  copilot の本体と LLM のインターフェースのあいだの会話の形は、どの LLM にも依らない形にしてある(`copilot/llm.py`)。LLM を替える時に
  直すのは、このインターフェースの中の変換だけである。

## 引き換え
- 処理する場所をインドの中に限れない。LLM に渡すのはマスク済みの文だけなので、平文の加入者データは出ないが、
  事業者の Azure の外に出る。本番では 2(Data Zone の配置)に移す。
- API キーという鍵が1つ増える。鍵は Azure の Key Vault に置き、VM の上の `api` が起動時に VM のマネージド ID で読む
  (`deploy/azure/README.md`)。ディスクやリポジトリには置かない。入れ替えは管理者がポータルで行い、`api` を作り直す。
  本番では 2 のマネージド ID で LLM を直接呼び、鍵そのものを無くす。
- 価格は第三者の集計(2026-11)から入れた。OpenAI の価格のページとの照合はまだ。
