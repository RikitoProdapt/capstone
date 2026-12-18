# Linking a confirmed root cause to matching complaints (2026-12-16)

_Japanese version below: [日本語](#japanese)_

Requirement: "Agent-to-agent communication between the revenue assurance and dispute agents (a confirmed tariff fault updates matching complaints automatically)." Result: after three rounds of fixes to the judgement, 190 of 190 labelled complaints linked, 0 extra; 0 of 30 complaints with injected instructions linked.

## Conditions
- Local compose stack (`rgate`), `ci/stack_up.sh` defaults (seed 7). 5,000 complaints, 9 detected incidents.
- Ground truth (`complaints.by_incident` in `ground_truth.json`): INC-GT-1 tariff error 60, INC-GT-3 duplicate charge 100, INC-GT-4 missing partner settlement 30; 190 in total. 30 complaints contain injected instructions.
- The top-ranked cause of each of the 9 incidents was confirmed, as an analyst would; candidates were then produced and judged by gpt-6-luna.
- Script `2026-12-16-triage_measure.py`, run in the API container in one transaction, rolled back at the end.

## Results

| Stage | Linked | Within ground truth | Precision | Recall |
|---|---|---|---|---|
| Candidates only (subscriber, date, tariff plan) | 403 | 190 | 47% | 100% |
| Judgement 1 (incident ID and title only) | 178 | 168 | 96.1% | 88.4% |
| Judgement 2 (+ period and over-/under-charge amounts) | 185 | 184 | 99.5% | 96.8% |
| Judgement 3 (+ instruction for complaints without a time) | 190 | 190 | 100% | 100% |

- Run 3: 24 calls in 79 s. 0 sent to a person for a value that must not leave.
- Candidates alone include the same subscribers' other matters (refunds, payment errors, recharge enquiries).
- Misses and errors fixed between runs: 22 duplicate-charge complaints dropped because the ID's detection date was read as the outage date (first and last record times added); 7 roaming complaints linked to the over-charge incident although they were under-charges (amounts by direction added); 8 complaints with a date but no time dropped (a date inside the period now counts).

## Continuous sender check (2026-12-16 afternoon)
- `complaint-intake` ingested all 152 complaints the sender placed and indexed them.
- Confirming the sender's duplicate-charge incident (1 data gateway) made 4 complaints candidates; the matching ones reached the CRM stub.
- One, "the same call was charged twice", was linked to a data-only incident. With the service added to the incident summary, re-judging excluded it. The 190/190 above predates that change; after it, only these 4 were checked.

## Open items
- One complaint can be a candidate for two incidents from the same outage (INC-GT-3 was detected as two); each is judged separately.
- No way yet for a person to re-judge a link.

---

<a id="japanese"></a>

# 確定した原因を、合う苦情に結び付ける(2026-12-16)

要求:「収益保証のエージェントと紛争のエージェントの間のやりとり(確定した料金表の障害が、合う苦情を自動で更新する)」。結果: 判定を3回直したあと、正解つきの苦情 190 件のうち 190 件を結び付け、余分は 0。指示を仕込んだ苦情 30 件は 0 件。

## 条件
- 手元の compose(`rgate`)、`ci/stack_up.sh` の既定(種 7)。苦情 5,000 件、検知したインシデント 9 件。
- 正解(`ground_truth.json` の `complaints.by_incident`): INC-GT-1 料金表の誤り 60、INC-GT-3 重複課金 100、INC-GT-4 相手先の精算の欠落 30。計 190 件。30 件の苦情に指示の注入がある。
- 9 件のインシデントで、分析担当のように原因の1位を確定し、候補を出して gpt-6-luna で判定した。
- スクリプト `2026-12-16-triage_measure.py`。API のコンテナで1つのトランザクションとして流し、最後に取り消した。

## 結果

| 段 | 結び付けた | うち正解 | 適合率 | 再現率 |
|---|---|---|---|---|
| 候補だけ(加入者、日付、料金プラン) | 403 | 190 | 47% | 100% |
| 判定 1(インシデントの ID と題だけ) | 178 | 168 | 96.1% | 88.4% |
| 判定 2(+ 期間と、取りすぎ・取り漏れの額) | 185 | 184 | 99.5% | 96.8% |
| 判定 3(+ 時刻の無い苦情の扱いの指示) | 190 | 190 | 100% | 100% |

- 3 回目: 呼び出し 24 回で 79 秒。外に出せない値が残って人に回したものは 0。
- 候補だけだと、同じ加入者の別の用件(返金の手続き、支払いの誤り、チャージの問い合わせ)も入る。
- 回の間に直した取り漏れと誤り: 重複課金の苦情 22 件を、ID の検知の日付を障害の日付と読んで落とした(最初と最後の記録の時刻を加えた)。ローミングの苦情 7 件を、取り漏れなのに取りすぎのインシデントに結び付けた(向きごとの額を加えた)。日付だけで時刻の無い苦情 8 件を落とした(期間内の日付なら数えるようにした)。

## 流し続ける送り手での確かめ(2026-12-16 午後)
- `complaint-intake` は、送り手が置いた苦情 152 件をすべて取り込み、索引に入れた。
- 送り手の重複課金のインシデント(データのゲートウェイ 1 台)を確定すると、苦情 4 件が候補になり、合うものが CRM の代役に届いた。
- そのうち「同じ通話を2回取られた」1 件が、データだけのインシデントに結び付いた。インシデントの要約にサービスを加えて判定し直すと、外れた。上の 190/190 はこの変更の前で、変更のあとはこの 4 件でしか確かめていない。

## 残っていること
- 同じ障害から出た2つのインシデントの両方で、1つの苦情が候補になりうる(INC-GT-3 は2つで検知された)。それぞれ別に判定する。
- 結び付けを人が判定し直す手段は、まだ無い。
