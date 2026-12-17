# 2026-12-16 Linking a confirmed root cause to matching complaints (19.2)

_Japanese version below: [日本語](#japanese)_

## What we checked
Starting from root-cause confirmation, we compared the complaints linked to it with the ground truth. The ground truth is `complaints.by_incident` in the generated `ground_truth.json`.

## Conditions
- Local compose stack (`rgate`). Data at the `ci/stack_up.sh` defaults (seed 7, scale 1, peak-rate 0.1). 5,000 complaints, 9 detected incidents.
- Ground-truth complaints: INC-GT-1 (tariff error) 60, INC-GT-3 (duplicate charge) 100, INC-GT-4 (missing partner settlement) 30. 190 in total. 30 complaints contain an instruction injection.
- For the 9 incidents, we treated the top-ranked root cause as confirmed, produced candidates and judged them. This imitates the RA analyst's operation.
- Judging model: gpt-6-luna.
- Script: `2026-12-16-triage_measure.py`. Run inside the stack's API container. Everything ran in one transaction, rolled back at the end.

## Results

| Stage | Linked | Within ground truth | Precision | Recall |
|---|---|---|---|---|
| Candidates only (subscriber, date, tariff plan) | 403 | 190 | 47% | 100% |
| Judgement run 1 (only the incident ID and title passed) | 178 | 168 | 96.1% | 88.4% |
| Judgement run 2 (period and over-/under-charge amounts passed) | 185 | 184 | 99.5% | 96.8% |
| Judgement run 3 (handling of complaints without a time written into the instructions) | 190 | 190 | 100% | 100% |

- Run 3: 24 calls in 79 s. Of the 30 complaints with an instruction injection, 0 were linked. 0 were sent to a person because a value that must not leave remained.
- Candidates alone include complaints from the same subscriber about other matters: refund procedures, payment errors, recharge enquiries, and so on.

## What we fixed in the judgement
- The 22 misses in run 1 were duplicate-charge complaints dropped as "before the outage". It read the date in the incident ID (detection date, 12-15) as the outage date. We added the first and last record times per reconciliation to the incident summary.
- The 7 errors in run 1 linked complaints that roaming usage was not charged to the over-charge incident (TRF-023 roaming data). Those are missing partner settlement complaints. We added over-charge and under-charge amounts per reconciliation to the summary, and instructed that complaints in the opposite direction are a different matter.
- The 8 misses in run 2 were complaints with a date but no time. They were dropped as not verifiably inside the outage window. Customers usually do not write the time, so we instructed it to count a date inside the period.
- The 1 error in run 2 (CMP-004575) was judged a different matter in run 3.

## Open items
- One complaint can be a candidate for two incidents from the same outage. For example, INC-GT-3 was detected split across two network elements. Each is judged separately.
- There is no way yet to re-judge (a person changing related).

## Check with the continuous sender (2026-12-16 afternoon)
- On the local stack, `complaint-intake` ingested all 152 complaints placed by the continuous sender and added them to the search index.
- When the duplicate-charge incident raised by the sender (1 data gateway) was confirmed, 4 complaints from affected subscribers became candidates;
  the dispute agent judged them and sent the matching ones to the CRM stub (the 4 in the outbox arrived).
- One of the 4 was "the same call was charged twice", while the incident was data only. The incident summary passed to the judgement did not include which service,
  so it was linked. With the service per reconciliation added to the summary and re-judged, it was excluded as "a call complaint; the outage is data".
- The 190/190 in the table above was measured before the service was added to the summary. After adding it, it has been checked only on these 4.

---

<a id="japanese"></a>

# 2026-12-16 確定した原因を、合う苦情に結び付ける(19.2)

## 何を確かめたか
原因の確定から、合う苦情を結び付けた結果を正解と比べた。正解は生成物の `ground_truth.json` の `complaints.by_incident`。

## 条件
- 手元の compose のスタック(`rgate`)。データは `ci/stack_up.sh` の既定(種 7、scale 1、peak-rate 0.1)。苦情 5,000 件、検知したインシデント 9 件。
- 正解の苦情: INC-GT-1(料金の誤り)60 件、INC-GT-3(二重の課金)100 件、INC-GT-4(提携先の精算の抜け)30 件。合わせて 190 件。苦情 30 件には指示の注入がある。
- 9 件のインシデントで、順位の一番上の原因を確定したとして、候補を出して判定した。分析担当の操作をまねたものである。
- 判定のモデルは gpt-6-luna。
- スクリプトは `2026-12-16-triage_measure.py`。スタックの API のコンテナの中で動かした。全部を 1 つのトランザクションで行い、最後に巻き戻した。

## 結果

| 段階 | 結び付けた数 | 正解の中 | 適合率 | 再現率 |
|---|---|---|---|---|
| 候補だけ(加入者・日付・料金プラン) | 403 | 190 | 47% | 100% |
| 判定 1 回目(インシデントの ID と見出しだけを渡した) | 178 | 168 | 96.1% | 88.4% |
| 判定 2 回目(期間と、取りすぎか取り漏れかの額を渡した) | 185 | 184 | 99.5% | 96.8% |
| 判定 3 回目(時刻の無い苦情の扱いを指示に書いた) | 190 | 190 | 100% | 100% |

- 3 回目: 24 回の呼び出しで 79 秒。指示の注入を入れた苦情 30 件のうち、結び付いたものは 0 件。外に出せない値が残っていて人に回したものは 0 件。
- 候補だけでは、同じ加入者の別の用件の苦情が入る。返金の手順、支払いの誤り、チャージの問い合わせなどである。

## 判定を直したところ
- 1 回目の取りこぼし 22 件は、二重の課金の苦情を「障害より前」と落としたもの。インシデントの ID の日付(検知した日、12-15)を障害の日と読んでいた。インシデントの要点に、照合ごとの最初と最後の記録の時刻を入れた。
- 1 回目の誤り 7 件は、料金の取りすぎのインシデント(TRF-023 のローミングのデータ)に、ローミングの利用が課金されていないという苦情を結び付けたもの。これは提携先の精算の抜けの苦情である。要点に、照合ごとの取りすぎと取り漏れの額を入れ、向きの違う苦情は別の用件と指示した。
- 2 回目の取りこぼし 8 件は、日はあるが時刻の無い苦情。障害の時間の中か確かめられないとして落としていた。顧客はふつう時刻を書かないので、期間の中の日なら数えると指示した。
- 2 回目の誤り 1 件(CMP-004575)は、3 回目には別の用件と判定した。

## 残ること
- 1 件の苦情が、同じ障害の 2 つのインシデントの候補になることがある。たとえば INC-GT-3 は、2 つの網の機器に分かれて検知された。それぞれで判定する。
- 判定し直す口(人が related を変える)はまだ無い。

## 流し続けの送り手での確かめ(2026-12-16 午後)
- 手元のスタックで、流し続けの送り手が置いた苦情 152 件を `complaint-intake` がすべて取り込み、検索の索引に入れた。
- 送り手で起こした重複課金(データのゲートウェイ 1 台)のインシデントを確定すると、影響を受けた加入者の苦情 4 件が候補になり、
  争いのエージェントが判定して、合うものを CRM の代役に送った(送り箱の 4 件が届いた)。
- 4 件のうち 1 件は「同じ通話が2回引かれた」で、インシデントはデータだけだった。判定に渡すインシデントの要点に、どのサービスか
  を入れていなかったので、結び付いた。照合ごとのサービスを要点に入れて判定し直すと、「通話の苦情で、障害はデータ」として外した。
- 上の表の 190/190 は、サービスを要点に入れる前の測り方。入れた後は、この 4 件でしか確かめていない。
