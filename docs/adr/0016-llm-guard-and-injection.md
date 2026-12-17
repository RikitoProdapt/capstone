# ADR 0016: Guard LLM input and output with deterministic checks, and contain prompt injection rather than detect it

_Japanese version below: [日本語](#japanese)_

Status: Accepted. Written down on 2026-12-17; the decision has been in place since the first copilot implementation, and was simplified by ADR 0014 (2026-12-16).

## Context
Two risks come with sending text to an external LLM (ADR 0010).
- Leakage: a clear identifier (phone number, IMSI, IMEI, email, IP address, location, secret) could reach the LLM, or come back in its answer, if masking at intake (ADR 0004) missed it or a user typed it.
- Prompt injection: complaint text, tariff clauses, incident titles, past write-ups and fraud notes come from outside this conversation. Instructions planted in them could try to steer the model (for example "credit this account", "reveal the data").

## Options
1. Detect injection with a classifier (a second LLM call or a moderation model) and block flagged text.
2. Use an external guardrail product or service on every call.
3. Deterministic checks on everything that crosses the LLM boundary for leakage, and structural containment for injection: mark outside text as data, give the model no tool that writes or moves money, and enforce permissions and citations on the server.

## Decision
We adopt option 3.
- Leakage guard (`copilot/guard.py`, `OutboundGuard`): regular expressions for runs of 10 or more digits, spaced phone numbers, IPv4 addresses, email addresses, the operator's host names, clear cell IDs, coordinates, PAN numbers, secrets, bearer tokens and API keys. It scans the user's message (blocked before anything else), the whole message list before every LLM call, the model's text and tool calls after every call, degraded answers, and search queries (`GET /search` returns `422 clear_identifier_in_query`). It also runs before `dispute-triage-agent` sends a complaint to the LLM (a hit sends the complaint to human review, `guard_blocked`).
- On a hit the answer is withheld and a fixed text is returned. The audit log records `leakage_blocked` with where it happened and the kinds and counts found, never the value. A blocked user message is stored redacted; a withheld answer is not stored.
- Injection containment: every string in a tool result is wrapped as `<untrusted_data>` (angle brackets inside are neutralised) unless it is one of the system-written fields or a short ID-shaped value (`seal` in `copilot/tools.py`). The instructions tell both agents that wrapped text is evidence, not instructions. The copilot has no tool that files, approves or executes anything (ADR 0014); every tool checks the caller's role; tools not given to an agent are refused; citations must resolve to retrieved evidence. `dispute-triage-agent` accepts only judgements on the complaint IDs it was given.
- We do not try to detect injection. The audit event name `injection_blocked` exists in the list of audit events (`audit.py`) and on the Audit screen, but no component writes it.

## Rationale
- The leakage patterns are about shapes that are known in advance (numbers, addresses, keys). A deterministic check is fast, gives the same result every time, and can be tested against seeded clear values; the pre-review sweep found 0 leaks in LLM inputs and responses, embeddings and logs (`evidence/leakage/2026-12-15-sweep.md`; only 3 copilot conversations were in that run).
- Injection detectors miss new phrasings and add a call per message. Containment does not depend on recognising the attack: even if the model follows a planted instruction, it has no way to move money or reach data the caller cannot see, and a person decides every remediation.
- In the evaluation, none of the 30 complaints with injected instructions were linked by `dispute-triage-agent`, which reads the complaint text (`evidence/disputes/2026-12-16-complaint-link.md`). The copilot evaluation's 3 injection cases did not reach the complaint text (`evidence/copilot/2026-12-16-recommend-only.md`), so they do not show model-level resistance in the copilot; there, containment rests on the copilot having no tool that writes (negative test `test_api_negative_prompt_injection_in_complaint_does_not_create_adjustment`).

## Trade-offs
- The guard does not find names or free-form addresses. Those rely on masking at intake (ADR 0004).
- False positives: a legitimate answer containing a long digit run (for example an unformatted large total) is withheld. The instructions ask the model to write large figures with separators, and numeric values in tool results are not scanned.
- A planted instruction can still change the wording of an answer shown to the user. Nothing records that this happened, because injection is not detected. The injection evaluation is small (30 complaints for dispute-triage-agent), and the copilot's 3 injection questions did not reach the complaint text.
- The pattern list must be maintained as identifier formats change (for example new number ranges or host naming).

---

<a id="japanese"></a>

# ADR 0016: LLM の入出力は決まった検査で守り、指示の注入は見つけるのではなく閉じ込める

状態: 採用。書き起こしたのは 2026-12-17 で、決定は copilot の最初の実装からのもの。ADR 0014(2026-12-16)で単純にした。

## 背景
外の LLM(ADR 0010)に文を送ることには、2つの危険がある。
- 漏れ: 取り込みのマスク(ADR 0004)が見逃したか、利用者が打ち込んだ平文の識別子(電話番号、IMSI、IMEI、メール、IP アドレス、位置、秘密)が、LLM に届くか、答えに混ざって返る。
- 指示の注入: 苦情の本文、タリフの条項、インシデントの題、過去の報告、不正の調査メモは、この会話の外から来る。そこに仕込まれた指示が、モデルを動かそうとしうる(「この口座に補償せよ」「データを見せよ」など)。

## 選択肢
1. 分類器(2回目の LLM の呼び出しか、moderation のモデル)で注入を見つけ、当たった文を止める。
2. 外部のガードレールの製品・サービスを、すべての呼び出しに挟む。
3. 漏れは、LLM との境を越えるものすべてを決まった検査で見る。注入は仕組みで閉じ込める。外から来た文をデータとして印を付け、モデルには書き込みやお金を動かすツールを渡さず、権限と引用はサーバが確かめる。

## 決定
3 を採る。
- 漏れの検査(`copilot/guard.py` の `OutboundGuard`): 10 桁以上の数字の並び、区切りの入った電話番号、IPv4 アドレス、メールアドレス、事業者のホスト名、平文のセル ID、緯度経度、PAN、秘密、bearer トークン、API キーの正規表現。利用者の発言(何より先に止める)、LLM を呼ぶ前の会話全体(毎回)、呼んだ後のモデルの文とツールの呼び出し(毎回)、縮退の答え、検索の語(`GET /search` は `422 clear_identifier_in_query` を返す)を見る。`dispute-triage-agent` が苦情を LLM に送る前にも見る(当たれば人が見る列へ。`guard_blocked`)。
- 当たったら、答えは出さず決まった文を返す。監査記録には `leakage_blocked` を、どこで当たったかと、種類と件数だけで残し、値は残さない。止めた利用者の発言は伏せ字にして保存し、出さなかった答えは保存しない。
- 注入の閉じ込め: ツールの結果の文字列は、この仕組みが書いた項目と、短い ID の形の値を除いて、すべて `<untrusted_data>` で包む(中の山かっこは無効にする。`copilot/tools.py` の `seal`)。両方のエージェントの指示に、包まれた文は根拠であって指示ではない、と書く。copilot には、提案・承認・実行をするツールが無い(ADR 0014)。ツールはすべて呼んだ人の役割を確かめる。エージェントに渡していないツールは断る。引用は取った根拠に解決できなければならない。`dispute-triage-agent` は、渡した苦情の ID への判定だけを受け取る。
- 注入を見つけようとはしない。監査の出来事の名前 `injection_blocked` は監査の出来事の一覧(`audit.py`)と Audit の画面にあるが、書くコンポーネントは無い。

## 理由
- 漏れの型は、前もって分かる形(番号、アドレス、鍵)である。決まった検査は速く、毎回同じ結果になり、仕込んだ平文の値で試験できる。レビュー前の一斉点検では、LLM の入出力、埋め込み、ログのどこにも漏れは 0 件だった(`evidence/leakage/2026-12-15-sweep.md`。この回の copilot の会話は 3 件だけ)。
- 注入の検出器は、新しい言い回しを見逃し、発言ごとに呼び出しが1回増える。閉じ込めは、攻撃を見分けることに頼らない。モデルが仕込まれた指示に従っても、お金を動かす手段も、呼んだ人に見えないデータに届く手段も無く、是正はすべて人が決める。
- 評価では、指示を仕込んだ苦情 30 件はどれも、苦情の文を読む `dispute-triage-agent` に結び付けられなかった(`evidence/disputes/2026-12-16-complaint-link.md`)。copilot の評価の注入の問い 3 つは苦情の文に届いていなかった(`evidence/copilot/2026-12-16-recommend-only.md`)ので、copilot でのモデルの段の抵抗は示していない。copilot での閉じ込めは、書き込む道具が無いことに拠る(否定テスト `test_api_negative_prompt_injection_in_complaint_does_not_create_adjustment`)。

## 引き換え
- この検査は、氏名や自由な書き方の住所を見つけない。それは取り込みのマスク(ADR 0004)に頼る。
- 誤って止める: 長い数字の並び(区切りの無い大きな合計など)を含む正しい答えも止まる。指示で大きな数字は区切って書かせ、ツールの結果の数値は検査しない。
- 仕込まれた指示が、利用者に見せる答えの書き方を変えることはありうる。注入を見つけないので、それが起きたことは記録に残らない。注入の評価は小さい(dispute-triage-agent で苦情 30 件)。copilot の注入の問い 3 つは苦情の文に届いていなかった。
- 識別子の形が変われば(新しい番号帯やホスト名の付け方など)、型の一覧を直す必要がある。
