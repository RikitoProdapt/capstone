# Where AI is used and why

_Japanese version below: [日本語](#japanese)_

The LLM is used only where reading and writing text is the work: explaining bills, answering investigation questions, sorting complaints and grading explanations. Everything that must be exact, fast or auditable is code. As of 2026-12-17.

## 1. Where the LLM is used and where it is not

| Task | LLM | Reason |
|---|---|---|
| Ingestion, masking, checks | Not used | 20,000 records per second, no loss or duplicates, clear yes/no rules; must run when the LLM is down |
| Grouping alarms, ranking causes, impact amounts | Not used | Evidence can be counted; the same input must give the same answer for audit and remediation amounts (ADR 0018) |
| Explaining bills, answering incident questions | **Used** | Reading records and tariff clauses against a person's question is where staff spend most time ([`business-case.md`](business-case.md)); every answer carries citations the system checks exist |
| Proposing remediation | Recommendation text only | Targets and amounts come from detection results; a person files the proposal and it runs after approval (ADR 0014, 0017) |
| Matching complaints to a confirmed incident (`dispute-triage-agent`) | **Used** (fast model) | Complaints have no category and varied wording; code picks the candidates, the LLM judges each from masked text (ADR 0012) |
| Grading evaluations | Used as grader | Clarity and correctness of a reason are hard to grade by rule; amounts the grader extracts are compared with the answer in code |

When the LLM is down, detection keeps running and the copilot returns records-only answers marked "LLM unavailable" ([outage drill](../evidence/failures/2026-12-15-outages.md)).

## 2. Limits of the AI parts

- **Cause ranking is measured only on development data.** The true cause ranked first in 5/5 labelled incidents, on the data the detector was built on ([detector evaluation](../evidence/eval/2026-12-16-detector.md)).
- **No LLM in detection.** Detection covers only the coded rules; a new kind of anomaly shows up only as deviation rows for people to review.
- **The copilot's injection resistance comes from its design, not shown for the model.** The copilot has no tool that writes, so a planted instruction cannot create a proposal (`test_api_negative_prompt_injection_in_complaint_does_not_create_adjustment`). The copilot evaluation's injection cases did not reach complaint text; model-level resistance is shown only on dispute-triage-agent: 30 injected complaints, 0 linked ([complaint link](../evidence/disputes/2026-12-16-complaint-link.md)).
- **Latency.** P95 LLM time per answer: 6.6 s for billing inquiries on 12 billing questions (of 31; target 8 s), 16.4 s for revenue-assurance investigations (target 30 s) ([evaluation](../evidence/copilot/2026-12-16-recommend-only.md)).
- **400 users were not tested.** Capacity for them is estimated from a 50-user test run before the split into two agents ([`capacity-cost.md`](capacity-cost.md)).

---

<a id="japanese"></a>

# AI を使う所と、その理由

LLM を使うのは、文を読んで書くことが仕事そのものである所だけ: 請求の説明、調査の問いへの答え、苦情の仕分け、説明の採点。正確さ、速さ、監査が要る所はすべてコードで行う。2026-12-17 時点。

## 1. LLM を使う所と、使わない所

| 仕事 | LLM | 理由 |
|---|---|---|
| 取り込み、マスク、検査 | 使わない | 毎秒 2 万件、取り漏れも二重もなし、規則で白黒がつく。LLM が止まっても動く必要がある |
| アラームのまとめ、原因の順位、影響の額 | 使わない | 根拠を数えて出せる。監査と是正の額のため、同じ入力から同じ答えが要る(ADR 0018) |
| 請求の説明、インシデントの問いへの答え | **使う** | 記録と料金表の条項を、その人の問いに合わせて読み解く所が、いま担当が一番時間を使う所([`business-case.md`](business-case.md))。答えには必ず引用を付け、引用が実在するかをシステムが確かめる |
| 是正の提案 | 勧めの文だけ | 対象と額は検知の結果から出す。提案は人が出し、承認のあとに動く(ADR 0014、0017) |
| 苦情と確定したインシデントの結び付け(`dispute-triage-agent`) | **使う**(速いモデル) | 苦情には分類が無く、書き方もさまざま。候補はコードが選び、LLM がマスク済みの文から1件ずつ判定する(ADR 0012) |
| 評価の採点 | 採点役として使う | 理由の分かりやすさや正しさは規則で採点しにくい。採点役が読み取った額は、コードで正解と比べる |

LLM が止まったときは、検知は動き続け、copilot は「LLM が使えない」と示した記録だけの答えを返す([止める訓練](../evidence/failures/2026-12-15-outages.md))。

## 2. AI の部分の限界

- **原因の順位は、開発に使ったデータでしか測っていない。** 正解つきのインシデント 5 件すべてで正しい原因が1位だったが、検知を作るのに使ったデータでの結果([検知の評価](../evidence/eval/2026-12-16-detector.md))。
- **検知に LLM を使わない。** 検知できるのはコードにした規則の範囲だけ。新しい種類の異常は、程度側の表の行として人が見るしかない。
- **copilot の注入への強さは、つくりで示したもので、モデルで示したものではない。** copilot には書き込む道具が無いので、仕込まれた指示で提案は作れない(`test_api_negative_prompt_injection_in_complaint_does_not_create_adjustment`)。copilot の評価の注入の問いは苦情の文に届いていなかった。モデルの段での強さは dispute-triage-agent でだけ示した: 指示を仕込んだ苦情 30 件、結び付け 0 件([苦情の結び付け](../evidence/disputes/2026-12-16-complaint-link.md))。
- **応答の時間。** 1問の LLM の時間の P95: 請求の問い合わせ 6.6 秒(31 問のうち請求の 12 問。目標 8 秒)、収益保証の調査 16.4 秒(目標 30 秒)([評価](../evidence/copilot/2026-12-16-recommend-only.md))。
- **400 人は試していない。** その容量は、2つの agent に分ける前の 50 人の試験から見積もった([`capacity-cost.md`](capacity-cost.md))。
