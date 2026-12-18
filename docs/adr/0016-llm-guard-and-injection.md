# ADR 0016: Guard LLM input and output with deterministic checks, and contain prompt injection rather than detect it

_Japanese version below: [日本語](#japanese)_

Status: Accepted. Written down on 2026-12-17; in place since the first copilot implementation, simplified by [ADR 0014](0014-copilot-recommends-only.md) (2026-12-16).

## Context
Sending text to an external LLM ([ADR 0010](0010-llm-openai.md)) brings two risks. Leakage: a clear identifier missed by intake masking ([ADR 0004](0004-masking-at-intake.md)) or typed by a user could reach the LLM or come back. Injection: outside text (complaints, tariff clauses, fraud notes and the like) may carry planted instructions.

## Options
1. An injection classifier (second LLM or moderation model) that blocks flagged text.
2. An external guardrail service on every call.
3. Deterministic leakage checks at the LLM boundary, and structural containment of injection.

## Decision
Option 3.
- `OutboundGuard` (`copilot/guard.py`) matches digit runs of 10+, spaced phone numbers, IPv4, email, operator host names, clear cell IDs, coordinates, PAN, secrets, bearer tokens and API keys. It scans everything crossing the LLM boundary, degraded answers, search queries (`422 clear_identifier_in_query`) and complaints for `dispute-triage-agent` (`guard_blocked`).
- On a hit the answer is withheld and a fixed text returned; audit records `leakage_blocked` with location, kinds and counts, never the value.
- Containment: tool-result strings are wrapped as `<untrusted_data>` (`seal` in `copilot/tools.py`) and agents treat it as evidence, not instructions. Copilot has no tool that files, approves or executes; tools check the caller's role; citations must resolve to retrieved evidence.
- Injection is not detected. `injection_blocked` exists in `audit.py` and on the Audit screen, but nothing writes it.

Why: leaked identifiers have known shapes, so a deterministic check is fast, repeatable and testable; the sweep found 0 leaks in LLM inputs and outputs, embeddings and logs, with only 3 copilot conversations in that run ([evidence](../../evidence/leakage/2026-12-15-sweep.md)). Detectors miss new phrasings and add a call; containment works even if the model obeys a planted instruction.

## Trade-offs
- Names and free-form addresses are not matched; they rely on intake masking.
- False positives: real answers with long unformatted numbers are withheld; the model is told to use separators, and numeric tool values are not scanned.
- A planted instruction can still change an answer's wording, and nothing records it. Model-level evidence is small: 30 injected complaints, 0 linked by `dispute-triage-agent` ([evidence](../../evidence/disputes/2026-12-16-complaint-link.md)); copilot's 3 injection cases did not reach complaint text ([ADR 0014](0014-copilot-recommends-only.md)).
- Patterns need upkeep as identifier formats change.

---

<a id="japanese"></a>

# ADR 0016: LLM の入出力は決まった検査で守り、指示の注入は見つけるのではなく閉じ込める

状態: 採用。書き起こしたのは 2026-12-17 で、copilot の最初の実装からの決定。[ADR 0014](0014-copilot-recommends-only.md)(2026-12-16)で単純にした。

## 背景
外部の LLM に文を送ると([ADR 0010](0010-llm-openai.md))、危うさが2つある。漏れ:取り込みのマスク([ADR 0004](0004-masking-at-intake.md))が見落とした識別子や、利用者が打ち込んだ識別子が、平文で LLM に届く、または返ってくる。注入:外からの文(苦情、料金の条項、不正調査のメモなど)には、指示が仕込まれていることがある。

## 選択肢
1. 注入の分類器(2つ目の LLM、モデレーションのモデル)で、引っかかった文を止める。
2. 外部のガードレールのサービスを、呼び出しごとに通す。
3. LLM との境目で漏れを決まった検査で見て、注入は構造で閉じ込める。

## 決定
3 を採る。
- `OutboundGuard`(`copilot/guard.py`)は、10 桁以上の数字の並び、空白入りの電話番号、IPv4、メール、事業者のホスト名、平文のセル ID、座標、PAN、秘密、bearer トークン、API キーを型で見つける。見るのは、LLM との境目を行き来するものすべて、質の落ちた答え、検索の語(`422 clear_identifier_in_query`)、`dispute-triage-agent` に渡す苦情(`guard_blocked`)である。
- 見つかったら答えを出さず、決まった文を返す。監査には `leakage_blocked` を、場所・種類・数とともに残し、値は残さない。
- 閉じ込め:ツールの結果の文字列は `<untrusted_data>` で包み(`copilot/tools.py` の `seal`)、エージェントはそれを指示ではなく根拠として扱う。copilot には、出す・承認する・実行するツールが無い。ツールは呼んだ人の役割を確かめ、引用は取ってきた根拠に結びつかなければならない。
- 注入は見つけない。`injection_blocked` は `audit.py` と Audit の画面にあるが、書くものは無い。

理由:漏れる識別子は形が分かっているので、決まった検査は速く、毎回同じで、試験できる。点検では LLM の入出力、埋め込み、ログに漏れは 0 件だった。ただしその回の copilot の会話は 3 件だけ([証跡](../../evidence/leakage/2026-12-15-sweep.md))。検出器は新しい言い回しを見逃し、呼び出しも増える。閉じ込めは、モデルが仕込まれた指示に従っても効く。

## 引き換え
- 氏名や形の決まらない住所は型で見つからない。取り込みのマスクに頼る。
- 誤検知:区切りの無い長い数字を含む本当の答えは出さない。モデルには区切りを入れるよう指示し、ツールの数値は検査しない。
- 仕込まれた指示で答えの言い回しが変わることはありうるし、それを記録するものも無い。モデルについての証拠は少ない。注入を含む苦情 30 件で、`dispute-triage-agent` が結びつけたのは 0 件([証跡](../../evidence/disputes/2026-12-16-complaint-link.md))。copilot の注入の例 3 件は苦情の本文に届かなかった([ADR 0014](0014-copilot-recommends-only.md))。
- 識別子の形が変われば、型の一覧を直し続ける必要がある。
