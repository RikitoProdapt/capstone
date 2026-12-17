# Recovery drill: rolling back a faulty tariff release (over-charging) (2026-12-15)

_Japanese version below: [日本語](#japanese)_

> **Note on the data version (added 2026-12-17).** This drill ran on data made by the test-data generator as of 2026-12-15 (develop 7d4ccf0). "Matches the ground truth" below means the ground-truth table of that data (128 subscribers, Rs 5,160). The generator has changed since (for example, damaged records written by the sender are now included in the ground truth), and on current data the ground truth for INC-GT-1 is Rs 5,434 (`evidence/eval/2026-12-16-detector.md`). The drill has not been re-run on current data, so it is not claimed to match the current ground truth.

Requirement (from the brief): "Simulate a bad tariff configuration release that over-charges a group of subscribers, or a bad copilot release that leaks
subscriber identifiers. Show detection, roll back the tariff or release, identify every affected subscriber, run a verified compensating adjustment through
the approval workflow, and verify after recovery. Record the drill as a short postmortem." This drill covers the tariff release. Target: rollback within 15 minutes, with verification.

## Environment
- Docker Compose in the development container (project rgate). develop 7d4ccf0. Not the VM.
- Data: default volume of `ci/stack_up.sh` (7,043 subscribers, about 100,000 records in total). The incident is ground truth INC-GT-1: the tariff
  release at 2026-12-10 04:35 (version 9 of TRF-023) raised the roaming data (roam-data) rate from 1.00 to 3.00.
- All operations went through the API, as users with the same roles as on the screens (proposal analyst1, approval ops1 and fin1). The steps ran as one script.

## Timeline (UTC)
| Time | What happened |
|---|---|
| 19:10:23 | Start delivering the past period (including the incident) to the landing zone and Kafka |
| 19:10:49 | Detection: incident INC-20261215-3D5A2664 "Rating mismatch · rating group roam-data · tariff TRF-023" opens. Top root cause: tariff |
| 19:16:15 | RA analyst proposes a tariff rollback (TRF-023 to version 8). Evidence: the incident; back-out: "return to version 9 with the same approval" |
| 19:16:15–20 | Operations (ops1) and finance (fin1) approve → the executor rolls back on the OCS stub → reconciliation: expected version 8 = actual version 8 (clean). **5.2 s from proposal to reconciliation** |
| 19:16:20 | Trace every affected subscriber (paging through `/incidents/{id}/affected`): **128 subscribers, over-charge Rs 5,160.00. The same 128 as the ground-truth table, 0 missing and 0 extra** |
| 19:16:21 | Credit preview (`credit-preview`, the over-charged amount for each): 128 subscribers, Rs 5,160.00, within the proposer's limit |
| 19:16:21–26 | Propose bulk credit → ops1 and fin1 approve → sent to 128 subscribers → reconciliation: requested 5,160.00 = paid 5,160.00, all 128 done (clean). 5.0 s |
| 19:16:26 | Incident is "mitigated". The tariff change record shows "rollback version 8" |
| 19:17 | After recovery: the TRF-023 roam-data rate on the OCS stub is 1.00 (version 8, baseline). The faulty version 9 was 3.00 |

## What we verified
- Rollback within 15 minutes (5.2 s; excludes the time for people to press approve), with the version confirmed by reconciliation.
- Identification of affected subscribers exactly matches the ground-truth table (128 subscribers, Rs 5,160).
- Credits passed two approvers (operations and finance), were paid to everyone, and each paid amount was reconciled one by one against the OCS records.
- Proposal, approval, execution and reconciliation are in the audit log (`audit_log`).

## Postmortem
- **What happened**: a tariff release (TRF-023 version 9) tripled the roaming data rate. Over 4 days, 128 subscribers were over-charged a total of
  Rs 5,160.
- **How it was found**: the check that matches arriving usage records against the tariff document's rates (RATING_MISMATCH) fired and formed an incident grouped by tariff and
  rating group. The top-ranked root cause was the tariff (its time matches the tariff change record).
- **How it was rolled back**: the tariff rollback and a bulk credit of each over-charged amount, both run through the two-approver flow.
- **What went well**: identification of the impact exactly matched the ground truth, and the credit amounts matched the over-charges exactly. Rollback and credits took seconds.
- **Found and fixed during the drill** (both matter in a real incident):
  1. Right after a rebuild, ingestion could not read the reference tables (number ranges, cells) and silently tokenised everyone with region "unknown".
     As a result, the same subscriber got a different token from the subscriber ledger, and in the first drill every credit was held as "not in the ledger".
     Ingestion now refuses to start without the reference tables (b2c3921).
  2. The data rebuild deleted and recreated the reference-table directory, so the ingestion container could not see the new reference tables.
     Changed to delete only the contents (7d4ccf0).
- **Open items**:
  - The time from detection to the rollback proposal is human decision time and was not measured in this drill (the script proposed immediately).
  - Time to detection is not real streaming time, because 4 days of past data were delivered in tens of seconds ("incident within 5 minutes" in `docs/nfr.md`).
  - Post-recovery verification used the OCS rate. That new usage arriving after the rollback does not trigger the tariff error will be confirmed by keeping the sender
    running (on the VM's continuous-streaming environment).
  - Rollback from a copilot release that leaks identifiers (removing leaked values from logs, rebuilding the index) has no tooling and was not drilled.
    _Note added 2026-12-17:_ a clean-up tool, `racopilot.purge` (`services/src/racopilot/purge.py`, tested in `services/tests/purge_test.py`; procedure in `docs/vulnerability-response.md`), was added on 2026-12-16, after this drill. Rolling back a leaking release is still not drilled.

---

<a id="japanese"></a>

# 復旧の訓練: 料金設定の誤ったリリース(取りすぎ)から戻す(2026-12-15)

> **データの版についての注(2026-12-17 に追記)。** この訓練は、2026-12-15 時点の試験用データの生成(develop 7d4ccf0)で作ったデータで行った。下の「正解と一致」は、そのデータの正解の表(128 人、Rs 5,160)との一致のこと。生成はその後に変わっていて(例: 送り手が壊した記録も正解に載せるようにした)、今のデータでは INC-GT-1 の正解は Rs 5,434(`evidence/eval/2026-12-16-detector.md`)。今のデータで訓練をやり直してはいないので、今の正解と一致するとは言わない。

求められていること(課題文より。原文は英語の部分に引く): 料金設定の誤ったリリースで一部の加入者を取りすぎる事故か、加入者の識別子を漏らす copilot の誤ったリリースを模擬し、
検知 → 料金かリリースを巻き戻す → 影響を受けた加入者を全員特定する → 確かめた補償を承認の流れで実行する → 戻った後に確かめる。訓練は短い事後報告に残す。この訓練は料金設定のリリースを扱う。目標: 巻き戻しは 15 分以内、確かめつき。

## 環境
- 開発用のコンテナの Docker Compose(プロジェクト rgate)。develop 7d4ccf0。VM ではない。
- データ: `ci/stack_up.sh` の既定の量(加入者 7,043、合計 約10万件)。事故は正解 INC-GT-1: 2026-12-10 04:35 の料金設定の
  リリース(TRF-023 の版 9)で、ローミングのデータ(roam-data)の単価が 1.00 から 3.00 になった。
- 操作は全部 API で、画面と同じ役割の利用者で行った(提案 analyst1、承認 ops1 と fin1)。手順は1本のスクリプトで流した。

## 経過(UTC)
| 時刻 | 何が起きたか |
|---|---|
| 19:10:23 | 過去の期間(事故を含む)を受け口と Kafka に届け始める |
| 19:10:49 | 検知: インシデント INC-20261215-3D5A2664「Rating mismatch · rating group roam-data · tariff TRF-023」が開く。原因の1位は料金 |
| 19:16:15 | 分析担当が料金の巻き戻し(TRF-023 を版 8 へ)を提案。根拠はインシデント、戻し方は「同じ承認で版 9 に戻す」 |
| 19:16:15〜20 | 運用(ops1)と財務(fin1)が承認 → 実行役が課金システムの代役で巻き戻す → 突き合わせ: 期待の版 8 = 実際の版 8(clean)。**提案から突き合わせまで 5.2 秒** |
| 19:16:20 | 影響を受けた加入者を全員たどる(`/incidents/{id}/affected` のページ送り): **128 人、取りすぎ Rs 5,160.00。正解の表と同じ 128 人で、漏れも余りも 0** |
| 19:16:21 | 補償の見積もり(`credit-preview`、取りすぎた額ずつ): 128 人、Rs 5,160.00、提案者の上限の内 |
| 19:16:21〜26 | 一括の補償を提案 → ops1 と fin1 が承認 → 128 人に送る → 突き合わせ: 求めた額 5,160.00 = 払った額 5,160.00、128 件すべて済み(clean)。5.0 秒 |
| 19:16:26 | インシデントは「対処済み(mitigated)」。料金の変更の記録に「rollback 版 8」 |
| 19:17 | 戻った後: 課金システムの代役の TRF-023 の roam-data の単価は 1.00(版 8、基準)。誤った版 9 は 3.00 |

## 確かめたこと
- 巻き戻しは 15 分以内(5.2 秒。承認を人が押す時間は含まない)で、突き合わせで版を確かめた。
- 影響を受けた加入者の特定は、正解の表と完全に一致(128 人、Rs 5,160)。
- 補償は承認2人(運用と財務)を通り、全員に払い、払った額を課金システムの記録と1件ずつ突き合わせた。
- 監査の記録に、提案・承認・実行・突き合わせが残る(`audit_log`)。

## 事後報告(postmortem)
- **何が起きたか**: 料金設定のリリース(TRF-023 版 9)で、ローミングのデータの単価が 3 倍になった。4日間で 128 人が合わせて
  Rs 5,160 取りすぎになった。
- **どう見つけたか**: 到着した利用記録を、料金表の文書の単価と突き合わせる検査(RATING_MISMATCH)が鳴り、料金・
  レーティンググループでまとまったインシデントになった。原因の順位の1位は料金(料金の変更の記録と時刻が合う)。
- **どう戻したか**: 料金の巻き戻しと、取りすぎた額ずつの一括の補償を、どちらも承認2人の流れで実行した。
- **うまくいったこと**: 影響の特定が正解と完全に一致し、補償の額が取りすぎと過不足なく合った。巻き戻しと補償は数秒で済んだ。
- **訓練の中で見つけて直したこと**(どちらも本物の事故の時に効く):
  1. 作り直した直後の取り込みが参照表(番号帯、セル)を読めず、黙って全員の地域を「不明」にしてトークンを作っていた。
     そのため加入者台帳と同じ加入者が別のトークンになり、1回目の訓練では補償が全員「台帳に無い」で保留になった。
     取り込みは参照表が無ければ起動しないように直した(b2c3921)。
  2. データの作り直しが参照表のディレクトリを消して作り直すので、取り込みのコンテナから新しい参照表が見えなかった。
     中身だけを消すように直した(7d4ccf0)。
- **残ること**:
  - 検知から巻き戻しの提案までの時間は、人の判断の時間で、この訓練では測っていない(スクリプトが続けて提案した)。
  - 検知までの時間は、過去の 4 日分を数十秒で届けたので、本物の流れの時間ではない(`docs/nfr.md` の「インシデント 5 分」)。
  - 戻った後の確かめは、課金システムの単価で行った。戻した後に新しく届く利用で料金の誤りが鳴らないことは、送り手を
    動かし続けて確かめる(VM の流し続けの環境で)。
  - 識別子を漏らす copilot のリリースからの戻し(漏れた値をログから消し、索引を入れ直す)は、道具が無く訓練していない。
    _2026-12-17 に追記:_ この訓練の後、2026-12-16 に後片付けの道具 `racopilot.purge`(`services/src/racopilot/purge.py`、試験は `services/tests/purge_test.py`。手順は `docs/vulnerability-response.md`)を足した。漏らすリリースの巻き戻しは、いまも訓練していない。
