# ADR 0017: Remediation needs separate approvers within role limits, and is executed idempotently in batches with reconciliation

_Japanese version below: [日本語](#japanese)_

Status: Accepted. Written down on 2026-12-17; in place since the remediation flow was built.

## Context
Remediation moves money or changes charging: credits (single or bulk, up to tens of thousands of subscribers), tariff rollbacks and settlement holds. It needs approval by someone other than the requester, with an audit trail. Execution calls the OCS and can fail part way; a credit must never apply twice.

## Options
Approval:
1. One approver, no amount limits.
2. Maker-checker with role limits; two roles must approve the widest actions.
3. Automatic below a threshold, approval above.

Execution:
- a. One OCS call per remediation with the whole list.
- b. One call per subscriber with an idempotency key, committed per batch, then reconciled with the OCS.

## Decision
Options 2 and b (`services/src/racopilot/adjust/`, `services/src/racopilot/executor/`); flow in [workflow B](../reference/workflow-sequences.md).
- States: proposed → approved/rejected → executed/failed → reconciled/reversed (reconciled can still be reversed); only `adjust/service.py` changes them.
- No self-approval (`self_approval`) or double approval. Bulk credits and tariff rollbacks need `approver_ops` and `approver_finance`; others need one of them. Reversal needs the same approvals.
- Limits in `approval_limit` per role, action, kind and scope (per subscriber, counting the incident's other live credits, and total); no row means not allowed. Initial values are provisional ([ADR 0019](0019-working-assumptions.md)).
- A single credit under a live bulk credit is rejected (`covered_by_bulk_credit`) unless marked a separate matter. A bulk proposal covers at most 200,000 subscribers.
- `remediation-executor` sends credits per subscriber, keyed by remediation ID and subscriber token, in batches of 500 committed with an audit record. It holds subscribers that are unknown, churned or have a new holder.
- Each executed credit is reconciled with the OCS. One refused credit fails only that item; a refused rollback or hold fails the remediation.

Why: finance and audit expect maker-checker for actions that move money. Automatic execution would let a detection error or injected recommendation move money unseen. Idempotent per-subscriber calls make any crash resumable.

## Trade-offs
- The real OCS honouring idempotency keys is an assumption; here it is `billing-system-stub` ([ADR 0019](0019-working-assumptions.md)).
- Per-subscriber calls are slow; large-bulk throughput is unmeasured. End-to-end run: 128 subscribers (bulk) and 1 (single) ([evidence](../../evidence/adjustments/2026-12-16-single-and-bulk.md)).
- Mismatches at reconciliation (partly applied credits) are left to a person, not retried.

---

<a id="japanese"></a>

# ADR 0017: 是正は役割ごとの上限の中で別の人が承認し、実行は二重にならない形でバッチに分けて行い、突き合わせる

状態: 採用。書き起こしたのは 2026-12-17 で、是正の流れを作った時からの決定。

## 背景
是正はお金を動かすか課金を変える。補償(個別、またはまとめて数万人まで)、料金の戻し、精算の保留である。頼んだ人とは別の人の承認と、監査の記録が要る。実行は OCS を呼ぶので途中で失敗しうる。補償は二重にしてはならない。

## 選択肢
承認:
1. 承認者1人、金額の上限なし。
2. 出す人と確かめる人を分け、役割ごとに上限を置く。影響の最も広いものは2つの役割が承認する。
3. しきい値より下は自動、上は承認。

実行:
- a. 是正1件につき、一覧全体で OCS を1回呼ぶ。
- b. 加入者ごとに冪等キーをつけて呼び、バッチごとに確定し、OCS と突き合わせる。

## 決定
2 と b を採る(`services/src/racopilot/adjust/`、`services/src/racopilot/executor/`)。流れは [workflow B](../reference/workflow-sequences.md)。
- 状態:proposed → approved/rejected → executed/failed → reconciled/reversed(reconciled からも reversed にできる)。状態を変えるのは `adjust/service.py` だけ。
- 自分の提案は承認できず(`self_approval`)、同じ人が2回承認することもできない。まとめての補償と料金の戻しは `approver_ops` と `approver_finance` の両方、ほかはどちらか1人。取り消しにも同じ承認が要る。
- 上限は `approval_limit` に、役割・操作・種類・範囲ごとに、加入者ごと(同じインシデントのほかの生きている補償も数える)と合計で置く。行が無い組み合わせは許さない。初めの値は仮([ADR 0019](0019-working-assumptions.md))。
- まとめての補償がかかっている加入者への個別の補償は、別件の印が無ければ断る(`covered_by_bulk_credit`)。まとめての提案は1件 20 万人まで。
- `remediation-executor` は、是正の ID と加入者のトークンから作るキーで、加入者ごとに補償を送る。500 件ずつのバッチで、監査の記録と一緒に確定する。台帳に無い、解約した、持ち主が替わった加入者の分は止める。
- 実行した補償は、OCS と突き合わせる。補償が1件断られても失敗するのはその1件だけだが、料金の戻しや精算の保留が断られたら是正全体が失敗する。

理由:お金を動かす操作には、出す人と確かめる人を分けることを、財務と監査は求める。自動の実行では、検知の誤りや注入された勧めが、人が見ないままお金を動かしうる。加入者ごとに冪等に呼べば、どこで落ちても続きから再開できる。

## 引き換え
- 本物の OCS が冪等キーを守ることは仮定で、ここでは `billing-system-stub` である([ADR 0019](0019-working-assumptions.md))。
- 加入者ごとの呼び出しは遅い。大きなまとめての補償の処理量は測っていない。通しの試験は、まとめて 128 人と個別 1 人だった([証跡](../../evidence/adjustments/2026-12-16-single-and-bulk.md))。
- 突き合わせで合わないもの(一部だけ反映された補償)は人に任せ、自動ではやり直さない。
