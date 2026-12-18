# ADR 0019: How data arrives, and the working assumptions to confirm with the operator

_Japanese version below: [日本語](#japanese)_

Status: Accepted as working assumptions (data arrival 2026-12-14; this list written down on 2026-12-17). Every item is to be confirmed with the operator before production.

## Context
Parts of the design depend on operator facts not yet confirmed: data delivery, lateness, partner contracts, approval limits and business figures. This record lists the values we chose so they get confirmed.

## Options
1. Wait for the operator's answers before building the affected parts.
2. Pick a reasoned value for each, configurable where possible, and list it here.

## Decision
Option 2. Each value is configuration or a table row, so confirming it needs no redesign.

| Assumption | Value | Where | Why | If wrong |
|---|---|---|---|---|
| Data delivery | Usage, settlement: SFTP files (`file-inbox`; rename = arrival). Recharges, element logs: Kafka streams. Register (full each time), complaints, tariffs: files in `landing/` | [contracts 4.0, 4.2](../reference/contracts.md) | Usual operator practice | Intake changes; checks unchanged |
| Subscriber window (resend, duplicate, balance ledger) | 1 hour by arrival time | `CHECKS_SUBSCRIBER_WINDOW_MINUTES` ([ADR 0011](0011-bounded-subscriber-state.md)) | State about 25 GB at 20,000/s (estimate) | Later records missed; needs daily reconciliation (not built) |
| Other retention (sequences, re-checks) | 168 hours | `CHECKS_RETENTION_HOURS` ([pipeline/README.md](../../pipeline/README.md)) | Covers files up to a week late | Later counterparts unmatched |
| Settlement tolerance | 0.5% of partner amount (min 0.01); counts exact | `AMOUNT_TOLERANCE` in `SmallChecks.java` | Roaming is computed in SDR and converted | Set from each partner's contract |
| Allowed clock drift | 300 s | `INTAKE_MAX_CLOCK_AHEAD_SECONDS` | NTP drift plus margin; validation, not detection | Match the operator's clock discipline |
| Approval limits per role | e.g. care agent Rs 500 single; RA analyst Rs 2,000 single, Rs 10 million bulk total | `DEFAULT_LIMITS` (`auth/seed.py`) → `approval_limit` ([ADR 0017](0017-remediation-approval-and-execution.md)) | Needed to test approvals | Business sets them; no code change |
| Bulk per-subscriber limit | Rs 5,000 (above Rs 2,000 single) | same | One subscriber over refuses the whole bulk; a VM tariff error put 144 above the earlier Rs 500 ([live operator](../reference/live-operator.md)) | Too low blocks bulk; too high raises one payout |
| OCS idempotency | Same key, same result | `billing-system-stub` ([ADR 0017](0017-remediation-approval-and-execution.md)) | Safe resend after a crash | Double credits need another guard |
| CRM duplicate handling | Repeated `update_id` ignored | `crm-stub`, `disputes/links.py` ([ADR 0012](0012-complaint-link.md)) | Outbox resends after failures | Duplicates reach the contact centre |
| Complaints system of record | Operator's CRM; we hold copies | `crm-stub` ([ADR 0012](0012-complaint-link.md)) | Already exists | Intake and update paths change |
| Existing alarms | 150+ types migrated one by one | [ADR 0008](0008-existing-alarms.md) | Breakdown unknown | Migration plan changes |
| Incident answer time | P95 30 s (billing inquiry stays 8 s) | [ADR 0013](0013-two-agents.md) | No customer waiting | RA agent's model or tools change |
| ARPU for the business case | Rs 220/month | [business case](../business-case.md) | Public Q2 FY27: Airtel 271, Jio 218.8, Vi 180 | Business-case figures scale |
| Time to stop today; RA effort | 3 days; 2 person-days per case today, 0.5 with this system | [business case](../business-case.md) | "For days" in the brief; effort estimated | Savings change |

## Trade-offs
- Evidence was measured under these values (e.g. the 1-hour window); a large change means re-measuring.
- Until confirmed, behaviour can be wrong: e.g. a partner allowed over 0.5% raises false settlement alarms.

---

<a id="japanese"></a>

# ADR 0019: データの届き方と、事業者に確かめる仮の前提

状態: 仮の前提として採用(データの届き方は 2026-12-14、この一覧は 2026-12-17 に書き起こした)。下の項目はすべて、本番の前に事業者に確かめる。

## 背景
設計の一部は、まだ確かめていない事業者の事実に依る。データの届け方、遅れ、相手事業者との契約、承認の上限、事業の数字である。選んだ値を、確かめ忘れないようここにまとめる。

## 選択肢
1. 事業者の答えを待ってから、関係する部分を作る。
2. 理由のある値を選び、できるだけ設定で変えられるようにし、ここに並べる。

## 決定
2 を採る。どの値も設定か表の行なので、確かめた結果を入れるのに作り直しは要らない。

| 前提 | 値 | 場所 | 理由 | 違ったら |
|---|---|---|---|---|
| データの届き方 | 利用と精算:SFTP のファイル(`file-inbox`、名前を変えた時が到着)。チャージと装置のログ:Kafka の流れ。台帳(毎回全件)、苦情、料金表:`landing/` のファイル | [contracts 4.0、4.2](../reference/contracts.md) | 事業者のふつうのやり方 | 取り込みが変わる。検査は変わらない |
| 加入者の窓(再送、重複、残高の台帳) | 届いた時刻で 1 時間 | `CHECKS_SUBSCRIBER_WINDOW_MINUTES`([ADR 0011](0011-bounded-subscriber-state.md)) | 毎秒 2 万件で状態は約 25 GB(見積もり) | 遅れた記録は漏れる。日次の突き合わせ(未作成)が要る |
| ほかの保持(連番、見直し) | 168 時間 | `CHECKS_RETENTION_HOURS`([pipeline/README.md](../../pipeline/README.md)) | 1 週間までの遅れたファイルに対応 | それより遅い相手は照合されない |
| 精算の許容差 | 相手の額の 0.5%(最小 0.01)。件数は完全一致 | `SmallChecks.java` の `AMOUNT_TOLERANCE` | ローミングは SDR で計算して換算する | 相手ごとの契約で決める |
| 許す時計のずれ | 300 秒 | `INTAKE_MAX_CLOCK_AHEAD_SECONDS` | NTP のずれと余裕。入力の検証で、検知ではない | 事業者の実際の時計の管理に合わせる |
| 役割ごとの承認の上限 | 例:窓口は個別 Rs 500。分析担当は個別 Rs 2,000、まとめての合計 Rs 1,000 万 | `DEFAULT_LIMITS`(`auth/seed.py`)→ `approval_limit`([ADR 0017](0017-remediation-approval-and-execution.md)) | 承認を試すのに要る | 事業側が決める。コードは変えない |
| まとめての補償の加入者ごとの上限 | Rs 5,000(個別の Rs 2,000 より上) | 同上 | 1人でも超えると全体が断られる。VM の料金の誤りで 144 人が前の Rs 500 を超えた([live operator](../reference/live-operator.md)) | 低すぎると通らない。高すぎると1人に払える額が上がる |
| OCS の冪等性 | 同じキーには同じ結果 | `billing-system-stub`([ADR 0017](0017-remediation-approval-and-execution.md)) | 落ちた後に安全に送り直せる | 二重の補償に別の守りが要る |
| CRM の重複の扱い | 受け取り済みの `update_id` は無視する | `crm-stub`、`disputes/links.py`([ADR 0012](0012-complaint-link.md)) | 失敗の後に outbox から送り直す | 窓口に重複が届く |
| 苦情の原本 | 事業者の CRM。こちらは写しを持つ | `crm-stub`([ADR 0012](0012-complaint-link.md)) | すでにある | 取り込みと更新の道が変わる |
| 既存のアラーム | 150 種類以上を1つずつ移す | [ADR 0008](0008-existing-alarms.md) | 内訳が分からない | 移す計画が変わる |
| インシデントの答えの時間 | P95 30 秒(請求の問い合わせは 8 秒のまま) | [ADR 0013](0013-two-agents.md) | 客を待たせていない | 収益保証のエージェントのモデルかツールを変える |
| 事業計画の ARPU | 月 Rs 220 | [business case](../business-case.md) | 公開の Q2 FY27:Airtel 271、Jio 218.8、Vi 180 | 事業計画の数字が比例して変わる |
| 今止めるまでの時間、分析の手間 | 3 日。1件あたり今 2 人日、このシステムで 0.5 | [business case](../business-case.md) | 課題文の「数日」。手間は見積もり | 節約の数字が変わる |

## 引き換え
- 証跡はこれらの値で測った(たとえば窓 1 時間)。値を大きく変えたら測り直す。
- 確かめるまでは、動きが実際と違いうる。たとえば 0.5% より広い許容の相手には、本物でない精算のアラームが出る。
