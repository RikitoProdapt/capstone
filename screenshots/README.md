# Screenshots

_Japanese version below: [日本語](#japanese)_

## How they were taken
- 2026-12-17, branch for the submission (after commit `f166d8c`), in a fresh clone of the repository.
- The system was started with `ci/stack_up.sh` only, as in the README: about 7,000 subscribers, about 100,000 records, 5 labelled incidents (seed 7). It settled in about 10 minutes. `ci/truth_check.py` then matched the ground truth for all 9 check types.
- The development container needs two local adjustments that are not part of the repository: `dev/images.sh` (adds the proxy certificate to base images) and a lower open-file limit for ClickHouse.
- No LLM key was set, so the Copilot panel is shown without an answer. Copilot answers are covered by the evaluation records in `evidence/eval/` and `evidence/copilot/`.
- Before taking the screenshots, one workflow was run through the API: `analyst1` confirmed the cause of the tariff incident and proposed a bulk credit of each subscriber's over-charge (140 subscribers, ₹5,434.00). `ops1` and `fin1` approved it. The executor credited all 140 subscribers, and reconciliation with the OCS stub matched (₹5,434.00 requested and credited).
- Viewport 1440×900, device scale 2. Some screenshots are full page.

## List
| File | User | What it shows |
|---|---|---|
| `01-login.png` | — | Login: user ID and password only |
| `02-incidents.png` | analyst1 | Incidents: open incidents ordered by impact, with cause, subscribers, over-charge and leakage |
| `03-incident-detail.png` | analyst1 | Incident detail of the tariff error: ranked causes with evidence, the confirmed cause, impact by circle and the most affected subscribers (masked tokens), the proposed credit waiting for two approvers, and the Copilot panel |
| `04-deviations.png` | analyst1 | Deviations: arrivals and volumes compared with the normal baseline |
| `05-tariffs.png` | analyst1 | Tariffs: recent tariff changes and incidents near them |
| `06-search.png` | analyst1 | Search over tariff documents, complaints and incidents |
| `07-approvals-pending.png` | ops1 | Approvals: the bulk credit waiting for the ops and finance approvers, with reason, evidence and rollback plan |
| `08-approvals-reconciled.png` | ops1 | Approvals, done: proposed → approved → executed → reconciled |
| `09-operations.png` | ops1 | Operations: revenue at risk, pipeline health, API and language model metrics, complaints, security events |
| `10-trace.png` | secadmin | Audit with one trace opened: the spans of the credit execution (`adjustment.execute`, `adjustment.batch`, `adjustment.reconcile`) and the audit records of the same trace |
| `11-audit.png` | secadmin | Audit log with the hash chain check ("Chain intact": hashes recomputed, without the external anchor). The denied access (`role_missing`) shown is the Operations screen asking for adjustments as security admin, not a negative test; that request was removed on 2026-12-20 |
| `12-bill.png` | care03 | Bills for one subscriber in the agent's own circle: balance, complaints linked to the known issue, the credit received, the bill explanation box and usage |

---

<a id="japanese"></a>

# スクリーンショット

## 撮り方
- 2026-12-17、提出用の枝(コミット `f166d8c` の後)、リポジトリをまっさらに複製したもので撮った。
- README のとおり `ci/stack_up.sh` だけで起こした(加入者 約7,000、記録 約10万件、正解つきのインシデント5件、種 7)。約10分で落ち着き、`ci/truth_check.py` で9種類の検査がすべて正解と一致した。
- 開発用のコンテナでは、リポジトリに入っていない手元の調整が2つ要る。`dev/images.sh`(元のイメージに中継の証明書を足す)と、ClickHouse の開けるファイル数の上限を下げること。
- LLM の鍵は入れていないので、Copilot の欄は答えの無い状態で写っている。Copilot の答えは `evidence/eval/` と `evidence/copilot/` の評価の記録で示している。
- 撮る前に、API で業務の流れを1回通した。`analyst1` が料金設定の誤りのインシデントの原因を確定し、加入者ごとの取りすぎの額を返す一括の補償を提案した(140人、₹5,434.00)。`ops1` と `fin1` が承認した。実行役が140人全員に補償し、OCS の代役との突き合わせが一致した(求めた額と補償した額がどちらも ₹5,434.00)。
- 画面の大きさは 1440×900、倍率 2。一部はページ全体。

## 一覧
| ファイル | 利用者 | 写っているもの |
|---|---|---|
| `01-login.png` | — | ログイン。利用者 ID とパスワードだけ |
| `02-incidents.png` | analyst1 | Incidents。開いているインシデントを影響の大きい順に、原因・加入者数・取りすぎ・取り漏れとともに |
| `03-incident-detail.png` | analyst1 | 料金設定の誤りのインシデントの詳細。根拠つきの原因の順位、確定した原因、サークルごとの影響と影響の大きい加入者(マスク済みのトークン)、2人の承認を待つ補償の提案、Copilot の欄 |
| `04-deviations.png` | analyst1 | Deviations。届き方と量を、ふだんの値と比べた表 |
| `05-tariffs.png` | analyst1 | Tariffs。最近の料金の変更と、その近くのインシデント |
| `06-search.png` | analyst1 | 料金表の文書・苦情・インシデントの検索 |
| `07-approvals-pending.png` | ops1 | Approvals。運用と財務の承認者を待つ一括の補償。理由・根拠・戻し方つき |
| `08-approvals-reconciled.png` | ops1 | Approvals の済んだもの。提案 → 承認 → 実行 → 突き合わせ |
| `09-operations.png` | ops1 | Operations。危うい売上、取り込みの健全さ、API と言語モデルの指標、苦情、セキュリティの出来事 |
| `10-trace.png` | secadmin | Audit で1つの trace を開いたところ。補償の実行の区間(`adjustment.execute`、`adjustment.batch`、`adjustment.reconcile`)と、同じ trace の監査の記録 |
| `11-audit.png` | secadmin | 監査の記録と、ハッシュの鎖の検査(「Chain intact」: ハッシュを計算し直したもので、外の控えとは照らしていない)。写っている拒否(`role_missing`)は、運用の画面がセキュリティ管理の役割で是正を問い合わせたもので、否定テストではない。この問い合わせは 2026-12-20 にやめた |
| `12-bill.png` | care03 | 自分のサークルの加入者1人の Bills。残高、既知の障害に結び付いた苦情、受けた補償、請求の説明の欄、利用 |
