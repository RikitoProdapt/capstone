# ADR 0017: Remediation needs separate approvers within role limits, and is executed idempotently in batches with reconciliation

_Japanese version below: [日本語](#japanese)_

Status: Accepted. Written down on 2026-12-17; the decision has been in place since the remediation flow was built.

## Context
Remediation moves money or changes charging: credits to subscribers (single or bulk), tariff rollbacks, and partner settlement holds. A bulk credit can reach tens of thousands of subscribers. The operator needs every such action to be approved by someone other than the person who asked for it, within limits set per role, with an audit trail. Execution talks to the online charging system (OCS) over a network and can fail or be interrupted part way; a credit must never be applied twice and the result must be checked against what the OCS actually applied.

## Options
Approval:
1. One approver for every remediation, with no amount limits.
2. Maker-checker: the proposer cannot approve; limits per role; two approvers from different roles for the actions with the widest effect.
3. Automatic execution below a threshold, approval above it.

Execution:
- a. One call per remediation to the OCS, with the whole list.
- b. One call per subscriber with an idempotency key, results committed per batch, then reconciliation against the OCS.

## Decision
We adopt options 2 and b (`services/src/racopilot/adjust/`, `services/src/racopilot/executor/`).
- States: proposed → approved or rejected; approved → executed or failed; executed → reconciled or reversed; reconciled → reversed. Only `adjust/service.py` changes states.
- Kinds: credit (single or bulk), tariff rollback (bulk) and settlement hold (single).
- The proposer cannot approve their own proposal (`self_approval`), and the same person cannot approve twice. Bulk credits and tariff rollbacks need two approvers, one `approver_ops` and one `approver_finance`; other kinds need one approver from either role.
- Limits come from the `approval_limit` table, per role, action (propose or approve), kind and scope, as a per-subscriber and a total amount. A combination with no row is not allowed. The per-subscriber limit counts the other live credits for the same incident. The initial values are provisional (ADR 0019).
- A single credit for a subscriber already covered by a live bulk credit is rejected (`covered_by_bulk_credit`) unless the proposer marks it as a separate matter. One bulk proposal covers at most 200,000 subscribers.
- Reversal needs the same approvals as the original (same roles, different people, not the requester).
- `remediation-executor` (clear zone) runs approved remediations. Credits are sent one subscriber at a time with a key derived from the remediation ID and subscriber token, so a resend returns the same result. Items are grouped in batches of 500; each batch's results are committed together with an audit record, and an interrupted batch is resent with the same keys. Before sending, it holds items whose subscriber is not in the register, has churned, or has a new holder since the over-charge began.
- When all items are done the remediation is `executed`; each credit is then checked against the OCS (same key, same amount, applied). If all match it becomes `reconciled`; otherwise it is left for a person (retry or reverse what was applied). An OCS refusal of one credit fails only that item; a refused tariff rollback or settlement hold fails the remediation.
- Every step is written to the audit log.

## Rationale
- Separating proposer and approver, and requiring operations and finance for the widest actions, is the control an operator's finance and audit functions expect for actions that move money.
- Limits in a table can be changed by the business without a code change.
- Automatic execution (3) would let an error in detection or an injected recommendation move money without a person looking at it.
- Per-subscriber idempotent calls make a crash at any point safe to resume; batching keeps the audit trail readable and bounds the work redone. Reconciliation catches a mismatch between what was requested and what the OCS applied.

## Trade-offs
- The OCS here is `billing-system-stub`. That the real OCS accepts an idempotency key and returns the same result for the same key is an assumption to confirm (ADR 0019).
- One call per subscriber is slow for very large bulk credits. Throughput of large bulk credits has not been measured; the end-to-end run covered 128 subscribers (bulk) and 1 subscriber (single) (`evidence/adjustments/2026-12-16-single-and-bulk.md`).
- Partly applied credits that fail reconciliation need a person to decide; they are not retried automatically.

---

<a id="japanese"></a>

# ADR 0017: 是正は役割ごとの上限の中で別の人が承認し、実行は二重にならない形でバッチに分けて行い、突き合わせる

状態: 採用。書き起こしたのは 2026-12-17 で、決定は是正の流れを作った時からのもの。

## 背景
是正は、お金を動かすか、課金を変える。加入者への補償(単発か一括)、料金の巻き戻し、提携先の精算の保留である。一括の補償は数万人に及びうる。事業者は、こうした操作がすべて、頼んだ人とは別の人に、役割ごとの上限の中で承認され、監査の記録が残ることを求める。実行は、課金システム(OCS)にネットワーク越しに頼むので、途中で失敗したり止まったりしうる。補償を2回足してはならず、結果は OCS が実際に行ったものと突き合わせる必要がある。

## 選択肢
承認:
1. どの是正も承認者1人。額の上限は無い。
2. 提案と承認を分ける。提案した本人は承認できない。役割ごとに上限を置く。影響の最も広い操作は、別の役割の2人が承認する。
3. しきい値より下は自動で実行し、上は承認にする。

実行:
- a. 是正1つにつき、OCS を1回、全員の一覧で呼ぶ。
- b. 加入者1人につき1回、二重にならないキーを付けて呼ぶ。結果はバッチごとに確定し、最後に OCS と突き合わせる。

## 決定
2 と b を採る(`services/src/racopilot/adjust/`、`services/src/racopilot/executor/`)。
- 状態: proposed → approved か rejected。approved → executed か failed。executed → reconciled か reversed。reconciled → reversed。状態を変えるのは `adjust/service.py` だけ。
- 種類: 補償(単発か一括)、料金の巻き戻し(一括)、精算の保留(単発)。
- 提案した本人は承認できない(`self_approval`)。同じ人は2回承認できない。一括の補償と料金の巻き戻しは、`approver_ops` と `approver_finance` の1人ずつ、2人の承認が要る。ほかの種類は、どちらかの役割の1人でよい。
- 上限は `approval_limit` の表から、役割・操作(提案か承認)・種類・範囲ごとに、1加入者あたりと合計の額で読む。行の無い組み合わせはできない。1加入者あたりの上限は、同じインシデントの生きているほかの補償と合わせた額に効く。初期値は仮の値である(ADR 0019)。
- 生きている一括の補償に含まれる加入者への単発の補償は、提案した人が別件だと明示しない限り断る(`covered_by_bulk_credit`)。一括の提案1つで扱えるのは 200,000 人まで。
- 取り消しには、元と同じ承認が要る(同じ役割、別々の人、依頼した本人は除く)。
- 承認済みの是正は `remediation-executor`(clear zone)が実行する。補償は加入者1人ずつ、是正の ID と加入者のトークンから決まるキーで送るので、送り直しても同じ結果が返る。500 件ずつのバッチに分け、バッチの結果は監査の記録と一緒にまとめて確定し、途中で止まったバッチは同じキーで送り直す。送る前に、台帳に無い、解約済み、取りすぎの始まりより後に持ち主が替わった加入者の分は止める。
- 全部終わったら `executed` にし、補償を1件ずつ OCS と突き合わせる(同じキー、同じ額、適用済み)。すべて合えば `reconciled`、合わなければ人の判断に回す(やり直すか、行えた分を取り消す)。OCS が補償の1件を断れば、その1件だけを失敗にする。料金の巻き戻しか精算の保留を断れば、是正を失敗にする。
- すべての段を監査記録に書く。

## 理由
- 提案と承認を分け、最も広い操作に運用と財務の両方を求めるのは、お金を動かす操作について事業者の財務と監査が求める統制である。
- 上限を表に置けば、業務の側がコードを変えずに変えられる。
- 自動の実行(3)は、検知の誤りや注入に釣られた勧めで、人が見ないままお金が動きうる。
- 加入者ごとに二重にならない呼び出しにすれば、どこで落ちても続きから安全に再開できる。バッチに分けると監査の記録が読みやすく、やり直す量も限られる。突き合わせで、頼んだものと OCS が行ったもののずれを拾う。

## 引き換え
- ここでの OCS は `billing-system-stub` である。本物の OCS がキーを受け付け、同じキーに同じ結果を返すことは、確かめる仮定である(ADR 0019)。
- 加入者1人ずつの呼び出しは、とても大きな一括の補償では遅い。大きな一括の補償の速さは測っていない。通しで動かしたのは一括 128 人と単発 1 人である(`evidence/adjustments/2026-12-16-single-and-bulk.md`)。
- 一部だけ行えて突き合わせに落ちた補償は、人が決める必要がある。自動ではやり直さない。
