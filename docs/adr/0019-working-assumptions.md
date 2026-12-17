# ADR 0019: How data arrives, and the working assumptions to confirm with the operator

_Japanese version below: [日本語](#japanese)_

Status: Accepted as working assumptions (data arrival 2026-12-14; this list written down on 2026-12-17). Every item below is to be confirmed with the operator before production.

## Context
Several parts of the design depend on facts about the operator that we have not been able to confirm yet: how data is delivered, how late and how often it is resent, partner contract terms, approval limits and business figures. We had to pick values to build and measure the system. This record lists them in one place, with the reason for each and what changes if it turns out wrong, so that they can be confirmed rather than forgotten.

## Options
1. Wait for the operator's answers before building the affected parts.
2. Pick a reasoned value for each, make it configurable where possible, and list it here as an assumption to confirm.

## Decision
We adopt option 2.

### How data arrives (`docs/contracts.md` 4.0)
- Usage records (from mediation) and partner settlements arrive as files placed in the SFTP landing zone (`file-inbox`). A file is written under a hidden name and renamed when complete; the rename is the arrival. `file-collector` feeds each line into Kafka (`op.usage.csv`, `op.usage.fw`, `op.settlement`).
- Recharges and network element logs arrive as streams, one event at a time, on Kafka (`op.recharge`, `op.log`).
- The subscriber register, complaints, tariff documents and reference tables arrive as files in `landing/` (`docs/contracts.md` 4.2). The register is delivered in full each time.
- Reason: this is how operators usually deliver these data: mediation systems and partners produce batch files, while the recharge platform and network elements emit events as they happen.
- If wrong: the intake side changes (`file-collector` or a stream connector); the checks read the same Kafka topics either way.

### Working values

| Assumption | Value | Where | Reason | If it is wrong |
|---|---|---|---|---|
| Subscriber window for resend checks, duplicate matching and the balance ledger | 1 hour, by arrival time | `CHECKS_SUBSCRIBER_WINDOW_MINUTES` (ADR 0011) | Bounds state at about 25 GB at 20,000 records per second (estimate) | Records later than the window are not seen by these in-stream checks; a daily reconciliation would be needed (not built) |
| Retention for other matching (sequences, re-checks) | 168 hours | `CHECKS_RETENTION_HOURS` (`pipeline/README.md`) | Covers late files over a week | Counterparts arriving later are not matched |
| Settlement amount tolerance | 0.5% of the partner's amount (at least 0.01); record counts must match exactly | `AMOUNT_TOLERANCE` in `pipeline/checks/.../SmallChecks.java` | Roaming settlement is computed in the partner's currency (SDR) and converted, so rounding and exchange differences occur | Set from the settlement contract with each partner |
| Clock drift allowed on arriving records | 300 seconds | `INTAKE_MAX_CLOCK_AHEAD_SECONDS` | NTP-synced element clocks drift by seconds; the rest is margin. Input validation, not a detection threshold | Adjust to the operator's actual clock discipline |
| Approval limits per role | Initial values, for example care agent up to Rs 500 for a single credit; RA analyst up to Rs 2,000 single, and Rs 5,000 per subscriber and Rs 10 million total for a bulk credit | `DEFAULT_LIMITS` in `services/src/racopilot/auth/seed.py`, stored in `approval_limit` (ADR 0017) | Values are needed to run and test the approval flow | The business sets them; they are table rows and change without code |
| Per-subscriber limit for a bulk credit | Rs 5,000 per subscriber, above the Rs 2,000 for a single credit (RA analyst and fraud investigator proposing; ops and finance approving) | `DEFAULT_LIMITS` in `services/src/racopilot/auth/seed.py` | A bulk credit is refused as a whole if any one subscriber is over the limit. On the VM, a 10-minute tariff error injected from the continuous sender (`docs/live-operator.md`) over-charged 144 subscribers by more than Rs 500 (the earlier bulk limit), so the whole bulk proposal was refused. (In the seed-7 test data, the tariff incident over-charges 140 subscribers by Rs 5,434 in total.) Provisional value | The operator sets it from the over-charge amounts its incidents actually produce; too low blocks whole bulk credits; too high raises how much one approved bulk credit can pay to a single subscriber |
| OCS idempotency | The OCS accepts an idempotency key on a credit and returns the same result for the same key | `billing-system-stub` (ADR 0017) | Needed for safe resends after a crash | A different mechanism is needed in `remediation-executor` to avoid double credits |
| CRM duplicate handling | The CRM ignores a complaint update with an `update_id` it has already received | `crm-stub`, `disputes/links.py` (ADR 0012) | Updates are resent from the outbox after failures | Duplicate status updates would reach the contact centre |
| Complaints system of record | The operator's CRM; this system receives copies of complaints and sends back status updates | `crm-stub` (ADR 0012) | Complaint handling already exists at the operator | Intake and update paths change |
| Existing alarms | The existing 150+ alarm types are migrated to this system's checks one by one | ADR 0008 | Their breakdown is not known | The migration plan changes |
| Response-time target for incident investigation | P95 30 seconds (billing inquiry stays at P95 8 seconds) | ADR 0013 | Analysts investigating are not keeping a customer waiting | The revenue assurance agent's model or tools would have to change |
| Monthly revenue per user (ARPU) for the business case | 220 rupees | `docs/business-case.md` | Public Q2 FY27 figures for India's three large operators (Airtel 271, Jio 218.8, Vi 180 rupees) | Revenue and savings figures in the business case scale with it |
| Time to notice and stop today; RA investigation effort | 3 days; 2 person-days per case today, 0.5 with this system | `docs/business-case.md` | "For days" in the operator's description; effort is an estimate | Savings figures in the business case change |

## Rationale
- Waiting (1) would have left the detection, remediation and evaluation untested. Each value above is either configurable or a table row, so confirming it is a configuration change, not a redesign.
- Keeping all of them in one list makes the confirmation with the operator a single, checkable task.

## Trade-offs
- Measurements in `evidence/` were taken under these values (for example the load tests with a 1-hour window). If a value changes a lot, the related measurement has to be repeated.
- Until confirmed, some behaviour may not match the operator's reality: for example a partner whose contract allows more than 0.5% will raise settlement alarms that are not real.

---

<a id="japanese"></a>

# ADR 0019: データの届き方と、事業者に確かめる仮の前提

状態: 仮の前提として採用(データの届き方は 2026-12-14、この一覧は 2026-12-17 に書き起こした)。下の項目はすべて、本番の前に事業者に確かめる。

## 背景
設計のいくつかの部分は、まだ確かめられていない事業者の事実に依っている。データの渡し方、どれだけ遅れて届き、どれだけ送り直されるか、提携先との契約の条件、承認の上限、業務の数字である。仕組みを作って測るために、値を決める必要があった。この記録は、それらを1か所に並べ、それぞれの理由と、違っていた時に何が変わるかを書く。忘れずに確かめるためである。

## 選択肢
1. 事業者の答えを待ってから、影響を受ける部分を作る。
2. それぞれに理由のある値を置き、できるものは設定で変えられるようにし、確かめる前提としてここに並べる。

## 決定
2 を採る。

### データの届き方(`docs/contracts.md` 4.0)
- 利用記録(中継の仕組みから)と提携先の精算は、ファイルで SFTP の受け口(`file-inbox`)に置かれる。ファイルは隠した名前で書かれ、書き終わると名前が変わる。名前が変わった時が到着である。`file-collector` が1行ずつ Kafka に入れる(`op.usage.csv`、`op.usage.fw`、`op.settlement`)。
- チャージと装置のログは、1件ずつの流れとして Kafka に届く(`op.recharge`、`op.log`)。
- 加入者の台帳、苦情、タリフの文書、参照の表は、`landing/` にファイルで届く(`docs/contracts.md` 4.2)。台帳は毎回全部が届く。
- 理由: 事業者はふつう、こう渡す。中継の仕組みと提携先はまとめたファイルを作り、チャージの仕組みと装置は起きた時に出来事を出す。
- 違っていたら: 取り込みの側(`file-collector` か、流れのコネクタ)が変わる。検査は、どちらでも同じ Kafka のトピックを読む。

### 仮の値

| 前提 | 値 | 場所 | 理由 | 違っていたら |
|---|---|---|---|---|
| 再送の確かめ、重複の照合、残高の台帳の加入者の窓 | 1 時間(届いた時刻で) | `CHECKS_SUBSCRIBER_WINDOW_MINUTES`(ADR 0011) | 毎秒 2 万件で状態を約 25GB に抑える(推定) | 窓より遅れた記録は、この流れの中の検査に入らない。日ごとの突き合わせが要る(作っていない) |
| ほかの照合(連番、判定し直し)の保持期間 | 168 時間 | `CHECKS_RETENTION_HOURS`(`pipeline/README.md`) | 1週間の遅れのファイルまで拾う | それより遅れて届いた相手とは照合しない |
| 精算の額の許容幅 | 相手先の額の 0.5%(最低 0.01)。件数は完全に一致すること | `pipeline/checks/.../SmallChecks.java` の `AMOUNT_TOLERANCE` | ローミングの精算は相手先の通貨(SDR)で計算して換算するので、端数と為替のずれが出る | 提携先ごとの精算の契約から決める |
| 届いた記録に許す時計のずれ | 300 秒 | `INTAKE_MAX_CLOCK_AHEAD_SECONDS` | NTP で合わせた装置の時計のずれは秒の単位で、残りは余裕。入力の確かめで、検知のしきい値ではない | 事業者の実際の時計の管理に合わせる |
| 役割ごとの承認の上限 | 初期値。たとえばお客様対応は単発の補償 Rs 500 まで、分析担当は単発で Rs 2,000 まで、一括の補償で1加入者 Rs 5,000・合計 Rs 1,000 万まで | `services/src/racopilot/auth/seed.py` の `DEFAULT_LIMITS`。`approval_limit` に入る(ADR 0017) | 承認の流れを動かして試すために値が要る | 業務の側が決める。表の行なので、コードを変えずに変わる |
| 一括の補償の1加入者あたりの上限 | 1加入者 Rs 5,000。単発の補償の Rs 2,000 より上(提案する分析担当と不正調査の担当、承認する ops と finance) | `services/src/racopilot/auth/seed.py` の `DEFAULT_LIMITS` | 一括の補償は、1人でも上限を超えると丸ごと断られる。VM で、流し続けの送り手から 10 分の料金の誤りを起こしたところ(`docs/live-operator.md`)、取りすぎが Rs 500(前の一括の上限)を超える加入者が 144 人いて、一括の提案が丸ごと断られた。(種 7 の試験データでは、料金のインシデントの取りすぎは 140 人・合計 Rs 5,434。)仮の値 | 事業者が、実際のインシデントで出る取りすぎの額から決める。低すぎると一括の補償が丸ごと止まり、高すぎると1回の承認で1人に払える額が大きくなる |
| OCS の二重防止 | OCS は補償のキーを受け付け、同じキーには同じ結果を返す | `billing-system-stub`(ADR 0017) | 落ちた後に安全に送り直すために要る | 補償を二重にしないため、`remediation-executor` に別の仕組みが要る |
| CRM の二重の受け取り | CRM は、受け取り済みの `update_id` の苦情の更新を無視する | `crm-stub`、`disputes/links.py`(ADR 0012) | 失敗の後、送り箱から送り直すため | 同じ状態の更新が窓口に重ねて届く |
| 苦情の正本 | 事業者の CRM。本システムは苦情の写しを受け取り、状態の更新を返す | `crm-stub`(ADR 0012) | 苦情の受付は事業者にすでにある | 取り込みと更新の通り道が変わる |
| 既存のアラーム | 既存の 150 種類以上のアラームは、本システムの検査に順に移す | ADR 0008 | 内訳が分かっていない | 移す計画が変わる |
| インシデントの調査の応答時間の目標 | P95 30 秒(請求の問い合わせは P95 8 秒のまま) | ADR 0013 | 調べている分析担当は、顧客を待たせていない | 収益保証のエージェントのモデルか道具を変える必要が出る |
| 事業の見積もりの1人あたりの月の収益(ARPU) | 220 ルピー | `docs/business-case.md` | インドの大手3社の Q2 FY27 の公開値(Airtel 271、Jio 218.8、Vi 180 ルピー) | 事業の見積もりの収益と節約の額が比例して変わる |
| いま気づいて止めるまでの時間、分析担当の調査の手間 | 3 日。1件あたり、いま 2 人日、本システムで 0.5 人日 | `docs/business-case.md` | 事業者の説明の「数日」から。手間は見積もり | 事業の見積もりの節約の額が変わる |

## 理由
- 待つ(1)と、検知、是正、評価が試されないままになる。上の値はどれも設定か表の行なので、確かめた結果は設定の変更で済み、作り直しにはならない。
- 1つの一覧にまとめると、事業者との確認が、1つの確かめられる作業になる。

## 引き換え
- `evidence/` の測定は、これらの値の下で行った(負荷試験の 1 時間の窓など)。値が大きく変われば、関係する測定はやり直す必要がある。
- 確かめるまでは、事業者の実態と合わない動きがありうる。たとえば、契約で 0.5% より広いずれを認める提携先では、実際には問題の無い精算のアラームが出る。
