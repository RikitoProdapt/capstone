# Recovery drill: rolling back a faulty tariff release (2026-12-15)

_Japanese version below: [日本語](#japanese)_

Requirement: "Simulate a bad tariff configuration release that over-charges a group of subscribers, or a bad copilot release that leaks subscriber identifiers. Show detection, roll back the tariff or release, identify every affected subscriber, run a verified compensating adjustment through the approval workflow, and verify after recovery. Record the drill as a short postmortem." Target: rollback within 15 minutes, with verification. This drill covers the tariff release.

Result: rollback reconciled 5.2 s after the proposal; all 128 affected subscribers identified and credited Rs 5,160.

> **Note on the data version (added 2026-12-17).** Ran on 2026-12-15 data (INC-GT-1: 128 subscribers, Rs 5,160); current data has Rs 5,434 (`evidence/eval/2026-12-16-detector.md`). Not re-run; bulk credit on current data: `evidence/adjustments/2026-12-17-bulk-credit-current-data.md`.

## Conditions
- Docker Compose in the development container, develop 7d4ccf0; not the VM. Default `ci/stack_up.sh` data (7,043 subscribers).
- Every step through the API as screen roles (proposer analyst1; approvers ops1, fin1), in one script.

## Timeline (UTC)
| Time | What happened |
|---|---|
| 19:10:49 | 26 s after delivery began: incident INC-20261215-3D5A2664 (rating mismatch, roam-data, TRF-023); top cause: tariff |
| 19:16:15 | Rollback of TRF-023 to version 8 proposed (back-out: version 9, same approval) |
| 19:16:15–20 | ops1, fin1 approve → OCS stub rolled back → reconciled at version 8. **5.2 s** |
| 19:16:20 | Affected subscribers traced (`/incidents/{id}/affected`): **128, Rs 5,160.00; 0 missing, 0 extra vs ground truth** |
| 19:16:21–26 | Bulk credit (preview within the proposer's limit) approved by ops1, fin1; paid and reconciled: Rs 5,160.00, 128/128. 5.0 s |
| 19:16:26 | Incident "mitigated"; change record shows "rollback version 8" |
| 19:17 | OCS stub roam-data rate 1.00 (version 8) |

Every step is in `audit_log`.

## Postmortem
- **What happened (INC-GT-1):** TRF-023 version 9, released 2026-12-10 04:35, raised roaming data from 1.00 to 3.00; over 4 days 128 subscribers were over-charged Rs 5,160.
- **Detection:** RATING_MISMATCH grouped the findings by tariff and rating group; the top cause, tariff, matched the change time.
- **Recovery:** rollback, then each over-charge credited, both with two approvers.
- **Fixed during the drill:** after a rebuild, ingestion ran without its reference tables and tokenised everyone with region "unknown", so every credit was held; it now refuses to start without them (b2c3921). The rebuild had recreated the tables' directory out of the container's view; it now deletes only the contents (7d4ccf0).

## Not covered
- Human time to propose and approve (the script acted at once).
- Real-time detection: 4 days of data arrived in tens of seconds (see `evidence/detection/2026-12-17-vm-alarm-to-incident.md`).
- New usage after the rollback; only the OCS rate was checked.
- A leaking copilot release. A clean-up tool, `racopilot.purge` (`docs/vulnerability-response.md`), was added on 2026-12-16, after this drill.

---

<a id="japanese"></a>

# 復旧の訓練: 誤った料金表のリリースを戻す(2026-12-15)

要求:「加入者の一群に取りすぎる誤った料金表の設定のリリースか、加入者の識別子を漏らす誤った copilot のリリースを模擬する。検知を示し、料金表かリリースを戻し、影響を受けた加入者をすべて特定し、確かめた補償を承認の流れで行い、復旧のあとで確かめる。訓練は短い postmortem として記録する」。目標は、確かめを含めて 15 分以内に戻すこと。この訓練は料金表のリリースを扱う。

結果: 提案から 5.2 秒で、戻しの突き合わせまで終わった。影響を受けた 128 人をすべて特定し、Rs 5,160 を補償した。

> **データの版についての注(2026-12-17 追記)。** 2026-12-15 のデータで行った(INC-GT-1: 128 人、Rs 5,160)。今のデータでは Rs 5,434(`evidence/eval/2026-12-16-detector.md`)。やり直していない。今のデータでの一括の補償は `evidence/adjustments/2026-12-17-bulk-credit-current-data.md`。

## 条件
- 開発用のコンテナの Docker Compose、develop 7d4ccf0。VM ではない。データは `ci/stack_up.sh` の既定(加入者 7,043)。
- 手順はすべて、画面と同じ役割で API から行った(提案 analyst1、承認 ops1 と fin1)。1つのスクリプトで流した。

## 時間の流れ(UTC)
| 時刻 | 起きたこと |
|---|---|
| 19:10:49 | 届け始めて 26 秒: インシデント INC-20261215-3D5A2664(rating mismatch、roam-data、TRF-023)。原因の1位は料金表 |
| 19:16:15 | TRF-023 を版 8 に戻す提案(戻し方: 同じ承認で版 9 に) |
| 19:16:15〜20 | ops1 と fin1 が承認 → OCS の代役で戻す → 版 8 で突き合った。**5.2 秒** |
| 19:16:20 | 影響を受けた加入者をたどる(`/incidents/{id}/affected`): **128 人、Rs 5,160.00。正解に対し取り漏れ 0、取りすぎ 0** |
| 19:16:21〜26 | 一括の補償(下見で提案者の上限の内)を ops1 と fin1 が承認。払って突き合わせ: Rs 5,160.00、128/128。5.0 秒 |
| 19:16:26 | インシデントは「mitigated」。変更の記録に「rollback version 8」 |
| 19:17 | OCS の代役の roam-data の料金は 1.00(版 8) |

どの手順も `audit_log` に残る。

## Postmortem
- **起きたこと(INC-GT-1):** 2026-12-10 04:35 にリリースした TRF-023 の版 9 で、ローミングのデータの料金が 1.00 から 3.00 になった。4 日で 128 人から Rs 5,160 を取りすぎた。
- **検知:** RATING_MISMATCH が finding を料金表と rating group でまとめた。原因の1位の料金表は、変更の時刻と合う。
- **復旧:** 料金表を戻し、それぞれの取りすぎを補償した。どちらも2人の承認を通した。
- **訓練の中で直したこと:** 作り直しのあと、取り込みが参照の表なしで動き、全員を地域「unknown」でトークン化したので、補償がすべて保留になった。参照の表が無ければ起動しないようにした(b2c3921)。作り直しが表のディレクトリを作り直し、コンテナから見えなくしていた。中身だけを消すようにした(7d4ccf0)。

## 扱っていないこと
- 提案と承認にかかる人の時間(スクリプトはすぐに動いた)。
- 実時間での検知: 4 日分のデータが数十秒で届いた(`evidence/detection/2026-12-17-vm-alarm-to-incident.md` を参照)。
- 戻したあとに届く利用。確かめたのは OCS の料金だけ。
- 漏らす copilot のリリース。後始末の道具 `racopilot.purge`(`docs/vulnerability-response.md`)は、この訓練のあと 2026-12-16 に加えた。
