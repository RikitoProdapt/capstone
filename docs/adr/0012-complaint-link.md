# ADR 0012: Propagate a confirmed root cause to the matching complaints (candidates from a deterministic process, judgment by dispute-triage-agent)

_Japanese version below: [日本語](#japanese)_

Status: Accepted (2026-12-16)

## Context
As a stretch, the operator asks that confirmed billing errors automatically update matching complaints. The master copy of complaints is in the CRM; we hold masked copies. Complaints from affected subscribers since the fault began include other matters (refunds, payment, recharge): on seed 7 only 190 of 403 candidates were about the fault. Complaints have no category, so only the text tells.

## Options
1. Link all candidates and send them to the CRM.
2. Separate them by keywords ("double", "overcharged").
3. Deterministic candidates, judged by an LLM separate from the billing inquiry agent.

## Decision
Option 3.
- On `PUT /incidents/{id}/confirm`, candidates go into `complaint_link`: affected subscribers, complaints from the day of the fault's first record, limited to the tariff plan if one is in scope. Later complaints are added too (as "credited" if the credit is already reconciled).
- `dispute-triage-agent` judges each candidate with `INQUIRY_AGENT_MODEL` (default gpt-6-luna; [ADR 0013](0013-two-agents.md)), given the masked complaint text and an incident summary (location, root cause, and per check: period, service, amount, over- or undercharge).
- Only matches go to the CRM, followed by "credited" after reconciliation or "withdrawn" if confirmation is withdrawn, sent in order from `crm_outbox`; the CRM drops duplicates by `update_id`.
- Each judgment records the judge, a one-sentence reason and the time.

Why: keywords cannot handle varied wording or tell over- from undercharges. Sorting complaints is simple reading, so a fast, cheap model suffices.

## Trade-offs
- Precision and recall were 100% (190/190), but on the same 403 candidates used over three runs to tune the instructions, so not an independent test. After the service was added to the summary only 4 were rechecked; unseen complaints are unmeasured ([evidence](../../evidence/disputes/2026-12-16-complaint-link.md)).
- Complaint text is wrapped, and only judgments on the IDs passed in are accepted; none of 30 injection complaints were linked. Text still holding values that must not leave is not sent and goes to human review (`review = guard_blocked`).
- Judgment depends on the model; reasons are kept, but a person cannot yet re-judge.
- A complaint can be a candidate for two incidents (one fault split in two) and is judged for each.
- If the LLM is down, confirmation and credits continue; candidates wait.

---

<a id="japanese"></a>

# ADR 0012: 確定した原因を、合う苦情に伝える(候補は決まった処理、判定は dispute-triage-agent)

状態: 採用(2026-12-16)

## 背景
発展の要求として、事業者は、課金の誤りが確定したら合う苦情を自動で更新することを求めている。苦情の原本は CRM にあり、こちらはマスク済みの写しを持つ。障害が始まってからの、影響を受けた加入者の苦情には、別の用件(返金、支払い、チャージ)も混ざる。seed 7 では候補 403 件のうち障害についてのものは 190 件だった。苦情には種別の欄が無く、本文でしか分からない。

## 選択肢
1. 候補をすべて結びつけ、CRM に送る。
2. 本文の語(「double」「overcharged」など)で分ける。
3. 候補は決まった処理で作り、請求の問い合わせのエージェントとは別の LLM が判定する。

## 決定
3 を採る。
- `PUT /incidents/{id}/confirm` で候補を `complaint_link` に入れる。影響を受けた加入者の、障害の最初の記録の日以降の苦情で、範囲に料金プランがあればそのプランに絞る。後から届いた苦情も足す(補償が突き合わせ済みなら「credited」で)。
- `dispute-triage-agent` が `INQUIRY_AGENT_MODEL`(既定 gpt-6-luna、[ADR 0013](0013-two-agents.md))で候補ごとに判定する。渡すのは、マスク済みの苦情の本文と、インシデントの要約(場所、原因、検査ごとの期間・サービス・金額・取りすぎか取り漏れか)である。
- CRM に送るのは合うものだけで、突き合わせの後に「credited」、確定を取り消したら「withdrawn」を、`crm_outbox` から順に送る。CRM は `update_id` で重複を落とす。
- 判定ごとに、判定したもの、1文の理由、時刻を残す。

理由:語では、さまざまな書き方に対応できず、取りすぎと取り漏れも分けられない。苦情の仕分けは単純な読み取りなので、速く安いモデルで足りる。

## 引き換え
- 適合率と再現率は 100%(190/190)だが、指示を3回直すのに使った同じ 403 件で測ったもので、独立した試験ではない。要約にサービスを足した後に確かめたのは 4 件だけで、見ていない苦情では測っていない([証跡](../../evidence/disputes/2026-12-16-complaint-link.md))。
- 苦情の本文は包んで渡し、受け付けるのは渡した ID への判定だけである。指示の注入を含む 30 件は1件も結びつかなかった。外に出してはならない値が残る本文は送らず、人の確認に回す(`review = guard_blocked`)。
- 判定はモデルに依る。理由は残すが、人が判定をやり直す手段はまだ無い。
- 1つの苦情が2つのインシデントの候補になりうる(同じ障害が2つに分かれた場合)。それぞれで判定する。
- LLM が止まっても、確定と補償は止まらない。候補は待つ。
