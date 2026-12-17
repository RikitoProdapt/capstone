# ADR 0012: Propagate a confirmed root cause to the matching complaints (candidates from a deterministic process, judgment by dispute-triage-agent)

_Japanese version below: [日本語](#japanese)_

Status: Accepted (2026-12-16)

## Context
The operator's requests include, as a stretch requirement, "communication between agents (when a billing error is confirmed, automatically update the matching complaints)". The master copy of complaints lives in the customer service desk's CRM; this side holds the ingested complaints (masked). ADR 0006 kept this in the design as an ordinary process rather than an agent.

Once built, a deterministic process alone turned out not to be enough. Picking up the complaints that affected subscribers filed since the fault began also brings in complaints about other matters: refund procedures, payment methods, recharge inquiries and so on. On near-production data (seed 7), 190 of the 403 candidates were complaints about the fault. Telling a complaint about another matter that "the root cause has been confirmed" would give the customer wrong guidance. Complaints have no category field, so whether one matches can be told only from its text.

## Options
1. Link all candidates and send them to the CRM.
2. Separate them by words in the text ("double", "overcharged", etc.).
3. Produce candidates with a deterministic process, and have a judge (an LLM), separate from the billing inquiry agent, decide whether the text is a complaint about that fault.

## Decision
We adopt option 3.
- On root-cause confirmation (`PUT /incidents/{id}/confirm`), candidates are inserted into `complaint_link`. Candidates are limited to complaints from affected subscribers that arrived on or after the day of the fault's first record. If the incident's scope includes a tariff, they are limited to complaints on that tariff plan.
- Complaints that arrive after confirmation are also added as candidates. The streaming sender drops complaints both during and after the fault. `complaint-intake` watches the complaint drop location and ingests them, and the `disputes` process, whenever the number of complaints changes, adds candidates for incidents whose root cause has been confirmed (confirmed or mitigated). If that subscriber has a credit whose reconciliation is complete, the candidate is inserted as "credited".
- The `disputes` process judges the candidates. The model is `INQUIRY_AGENT_MODEL`, the same as the billing inquiry agent (default gpt-6-luna; ADR 0013). What it is given for judgment is the incident summary and the complaint text (masked). The incident summary consists of the location, the confirmed root cause, and for each check the period, the service (data, voice, etc.), and the amount, with whether it is an overcharge or an undercharge.
- Only complaints whose text is judged to be about that fault are sent to the CRM. When the credit has gone through reconciliation, "credited" is sent; when the confirmation is withdrawn, "withdrawn" is sent. The executor sends them in order from the outbox (`crm_outbox`), and the CRM drops duplicate deliveries by `update_id`.
- Judgments are recorded: what made the judgment, a one-sentence reason, and the time. The billing inquiry side (copilot's subscriber cases, the billing screen) looks at the link and its status and tells the customer "the root cause has been confirmed, and the credit has been applied".

## Rationale
- 2 depends on how words are arranged. Customers write in many different ways, and it cannot separate complaints that point in opposite directions, such as overcharges and undercharges.
- The judgment in 3 is the same work as a person reading complaints and sorting them. A fast, cheap model is enough. It judged the 403 candidates in 24 calls and 79 seconds. Agreement with the ground truth was 100% for both precision and recall (190/190). This figure was measured on the same 403 candidates that were used to improve the instructions over three runs, so it is not an independent test. The service was added to the incident summary afterwards (a call complaint had been linked to a data-only incident); after that change it was checked on only 4 complaints. The record is `evidence/disputes/2026-12-16-complaint-link.md`.
- The judgment needed the incident's period and direction as input. The date in an incident ID is the date of detection, not the date the fault occurred. At first it was made to judge by the ID date, and it dropped 22 complaints as "before the fault". It had also linked 7 complaints saying that usage was not being charged to an overcharge fault.
- Complaint text is text from outside. It is wrapped when passed, and the only answer accepted is a judgment on the IDs of the complaints passed in. Instructions in the text cannot make it link a different complaint. None of the 30 complaints containing prompt injection were linked. If the text still contains values that must not leave, it is not sent and goes to the queue for human review (`review = guard_blocked`).
- If the LLM goes down, confirmation and credits do not stop. Candidates remain awaiting judgment and are judged in the next run.

## Trade-offs
- The judgment depends on the model's reading. A one-sentence reason is kept so that a person can review it. There is not yet a way to re-judge (a person changing related).
- A single complaint can be a candidate for two incidents (when the same fault is split into two incidents). It is judged for each.
- Accuracy on complaints not used for tuning, and with the service in the summary, has not been measured at scale.

---

<a id="japanese"></a>

# ADR 0012: 確定した原因を、合う苦情に伝える(候補は決まった処理、判定は dispute-triage-agent)

状態: 採用(2026-12-16)

## 背景
事業者の要望には、発展要件として「エージェント同士の連絡(料金の誤りが確定したら、合う苦情を自動で更新する)」がある。苦情の正本は窓口の CRM にあり、こちらは取り込んだ苦情(マスク済み)を持つ。ADR 0006 では、これをエージェントでなく通常の処理として設計に残していた。

作ってみると、決まった処理だけでは足りなかった。影響を受けた加入者の、障害が始まってからの苦情を拾うと、別の用件の苦情も入る。返金の手順、支払いの方法、チャージの問い合わせなどである。本番に近いデータ(種 7)では、候補 403 件のうち、障害の苦情は 190 件だった。別の用件の苦情に「原因が確定した」と伝えると、顧客には誤った案内になる。苦情には分類の欄が無く、合うかどうかは本文でしか分からない。

## 選択肢
1. 候補を全部、結び付けて CRM に送る。
2. 本文の語で分ける(「二重」「取りすぎ」など)。
3. 候補までは決まった処理で出し、本文がその障害の苦情かは、請求の問い合わせの担当とは別の判定役(LLM)が判定する。

## 決定
3 を採る。
- 原因の確定(`PUT /incidents/{id}/confirm`)で、候補を `complaint_link` に入れる。候補は、影響を受けた加入者の苦情のうち、障害の最初の記録の日以降に届いたものに限る。インシデントの場所に料金があれば、その料金プランのものに限る。
- 確定のあとに届いた苦情も候補に足す。流し続けの送り手は、障害の最中にも後にも苦情を置く。`complaint-intake` が苦情の置き場を見張って取り込み、`disputes` のプロセスが、苦情の数が変わるたびに、原因の確定したインシデント(確定・緩和済み)の候補を足す。その加入者に突き合わせの済んだ補償があれば「補償済み」で入れる。
- `disputes` のプロセスが、候補を判定する。モデルは請求の問い合わせの担当と同じ `INQUIRY_AGENT_MODEL`(既定 gpt-6-luna。ADR 0013)。判定に渡すのは、インシデントの要点と苦情の本文(マスク済み)。インシデントの要点は、場所、確定した原因、照合ごとの期間・サービス(data、voice など)・取りすぎか取り漏れかの額である。
- CRM に送るのは、本文がその障害の苦情と判定したものだけ。補償が突き合わせまで済んだら「補償済み」、確定が取り消されたら「取り消し」を送る。実行役が送り箱(`crm_outbox`)から順に送り、CRM は `update_id` で二重の受け取りを除く。
- 判定は記録に残す。何が判定したか、理由の一文、時刻である。請求の問い合わせの側(copilot の加入者の案件、請求の画面)は結び付きと状態を見て、顧客に「原因が確定した、補償は済んだ」と答える。

## 理由
- 2 は語の並べ方に頼る。顧客の書き方は多様で、取りすぎと取り漏れのように向きが逆の苦情も分けられない。
- 3 の判定は、人が苦情を読んで振り分ける仕事と同じである。モデルは速く安いもので足りる。候補 403 件を 24 回の呼び出し、79 秒で判定した。正解との一致は、適合率・再現率とも 100%(190/190)。この値は、指示を3回直すのに使ったのと同じ候補 403 件で測ったもので、独立した試験ではない。サービスはその後にインシデントの要点へ足した(通話の苦情が data だけのインシデントに結び付いたため)。足した後に確かめたのは 4 件だけである。記録は `evidence/disputes/2026-12-16-complaint-link.md`。
- 判定の材料には、インシデントの期間と向きが要った。インシデントの ID の日付は検知した日で、障害の起きた日ではない。初めは ID の日付で判定させ、22 件を「障害より前」と落とした。取りすぎの障害に、使った分が課金されないという苦情を 7 件結び付けてもいた。
- 苦情の本文は外から来た文である。包んで渡し、答えは渡した苦情の ID への判定だけを受け取る。本文の指示で、別の苦情を結び付けさせることはできない。指示の注入を入れた苦情 30 件は、どれも結び付かなかった。本文に外に出せない値が残っていれば送らず、人が見る列(`review = guard_blocked`)に回す。
- LLM が止まっても、確定や補償は止まらない。候補は判定待ちのまま残り、次の回に判定する。

## 引き換え
- 判定はモデルの読みに頼る。理由の一文を残し、人が見直せるようにした。判定し直す口(人が related を変える)はまだ無い。
- 1 件の苦情が 2 つのインシデントの候補になることがある(同じ障害が 2 つのインシデントに分かれたとき)。それぞれで判定する。
- 調整に使っていない苦情での精度と、サービスを要点に入れた後の精度は、まとまった数では測っていない。
