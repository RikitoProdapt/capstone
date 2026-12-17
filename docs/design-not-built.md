# Design for the Requirement 2 items not built

_Japanese version below: [日本語](#japanese)_

> **DESIGN, NOT BUILT.** Nothing on this page is implemented, run or tested. No result here is measured; every threshold is a proposal to agree with the operator.
> What the prototype does build for Requirement 2 (revenue-assurance and billing-inquiry agents, complaint notification between them, evaluation, LLM-as-judge, aggregation before the model, feedback loop, Operations screen) is in `docs/release-notes.md` section 1.

This page covers the items marked "Design only" in `docs/release-notes.md` section 1:

| Item | Section |
|---|---|
| Usage fraud patterns: SIM box, subscription fraud, recharge voucher abuse | 2 |
| Fraud agent | 3 |
| Partner settlement agent | 4 |
| Daily revenue forecasting per circle | 5 |

As of 2026-12-17. Field names are those of `docs/contracts.md` (chapter 5 for masked records, 4.2 for the register); component names are those of `docs/architecture.md`.

## 1. Rules every item keeps

The designs below change none of the rules the prototype already follows:

- **Masked data only.** Everything runs in the masked zone on tokens (`sub_token`, `imei_token`, `cell_cluster`, …). New fields are masked at intake by `parse-and-mask` or `tariff-complaint-ingest` (ADR 0004).
- **Detection is deterministic; the LLM does not detect.** Patterns are rules and aggregations in code; their results are findings, alarms or deviation rows (ADR 0003, 0018).
- **Agents explain and recommend; they never execute.** An agent has no tool that files, approves or executes anything. A person files a remediation from the screen, and it runs only after approval in Approvals (ADR 0014, 0017).
- **Same guard and permissions.** Every tool checks the caller's role on each request; outside text is wrapped as data; `OutboundGuard` checks every LLM input and output (ADR 0016).
- **Agents do not talk to each other freely.** They hand over through defined events in `case-db`, as complaint notification does today (ADR 0012): a person confirms a cause with `PUT /incidents/{id}/confirm`, and the existing flows follow.
- **A new case type is what justifies a new agent.** ADR 0013 kept fraud and settlement inside the revenue-assurance conversation because there was no separate entry point. Sections 3 and 4 add one each (a fraud case, a partner case); that is the condition for splitting them out.

## 2. Usage fraud patterns

| | SIM box | Subscription fraud | Recharge voucher abuse |
|---|---|---|---|
| Operator need | International calls terminated through local prepaid SIMs in gateways (interconnect bypass): the operator loses termination revenue and call quality drops | SIMs activated with false or borrowed identities, used heavily (roaming, data) and then abandoned; also one identity holding many SIMs | Vouchers redeemed twice, redeemed before they were sold, or brute-forced; balance credited without matching cash |
| Signals from data ingested today | Per `imei_token`: number of distinct `imsi_token` / `sub_token` in 24 h (SIM rotation in one device). Per `sub_token`: share of `service = voice` near 100%, no `data`/`sms`, call count per day, few distinct `cell_token` (static device), short `activation_date` age (`subscriber_profile`), recharges by `channel = retail` in round `amount`s | `subscriber_profile.activation_date` age, `status` changing to churned soon after; usage in the first 7 days (`quantity`, `service = roaming`, `rated_amount`) against new activations in the same `circle`; `account_token` and `imei_token` shared by many `sub_token`s; recharges per `channel` | Existing definite checks `RECHARGE_ARITHMETIC` and `BALANCE_CONTINUITY` (built) catch balance manipulation. Per `sub_token` / `channel`: recharge count and `amount` against the circle's usual pattern (deviation tables, `recharge` watch) |
| Data not in today's records | Call direction and the called/calling country code (the strongest signal: inbound international → outbound local). To add to `ra.usage` as `direction` and `peer_country` only (never the number) | ID document link. `id_doc_no` is removed at intake by design. Option: `tariff-complaint-ingest` counts SIMs per document in the clear zone and passes only `sims_per_id_doc`; needs the operator's legal approval (DPDP Act) | `voucher_serial`, `voucher_batch` on `op.recharge`, and a status feed from the voucher management system (generated / distributed / sold / redeemed). The PIN is a secret and is removed at intake |
| Where it runs | New scheduled job `fraud-pattern-scorer` over `analytics-store`, hourly, 24 h and 7 d windows (day-scale behaviour across subscribers of one device; not decidable from one record) | Same `fraud-pattern-scorer`, daily and after each register load | Definite part: new checks in `revenue-assurance-checks` (Flink), keyed by `voucher_serial`: `VOUCHER_DOUBLE_REDEMPTION`, `VOUCHER_STATUS_MISMATCH`. Deviation part: new dimensions in `baseline-deviation-aggregator` |
| Output | Finding per suspect (`control = FRAUD_SIM_BOX`, `ref_type = usage`, `detail` = the features) → alarm per `cell_cluster` × hour → incident with cause `fraud` | Finding per suspect (`FRAUD_SUBSCRIPTION`) → alarm per `circle` × day → incident with cause `fraud` | Definite: finding → alarm → incident (cause `fraud`). Deviation: rows on the Deviations screen, no alarm (ADR 0003) |

Common to all three:

- **Who sees what.** Counts and amounts on the incident are visible to `ra_analyst`. The per-subscriber suspect list and the features are restricted to `fraud_investigator` (new permission `fraud.read`), like fraud investigation notes today.
- **What happens to a suspect.** Barring a SIM or a device is not a remediation kind of this system. The fraud agent recommends it; the operator's fraud management system acts. Recovering balances wrongly credited uses existing remediation (credit reversal, settlement hold) through Approvals.
- **Evaluation.** Labelled cases: new injectors in `simulator/` (a device rotating SIMs; new activations with burst usage then churn; a voucher redeemed twice) next to the existing `fraud` injector (zero-rating abuse, INC-GT-5), plus the operator's confirmed historical fraud cases. Measured per pattern: precision of the top 50 suspects per day, recall on injected cases, false suspects per million subscribers per day, time to detect. Proposed bars: voucher definite checks 100% recall with 0 false findings (they are deterministic); SIM box and subscription fraud recall ≥ 80% on injected cases and precision ≥ 60% in the top 50, to be set with the fraud team on their history.
- **Open questions for the operator.** Which fraud management system exists today and whether this system should feed it or replace its queue; whether `direction`/`peer_country` and voucher fields can be added at mediation; whether a per-document SIM count is lawful; what investigators can handle per day (sets the length of the suspect list).

## 3. Fraud agent

| | |
|---|---|
| Operator need | A fraud investigator opens a fraud incident or a suspect and needs the evidence assembled (usage shape, device sharing, recharges, past notes) and a recommendation, in minutes rather than hours of queries |
| Case type and entry point | New case type `fraud` (a fraud incident, or one suspect from the restricted list). Opened from Incident detail or the suspect list. Conversation memory per case and per user, as today |
| Model | `RA_AGENT_MODEL` (strong model; low volume, depth needed, ADR 0013) |
| Tools | Existing: `get_incident_status`, `get_traffic_aggregate`, `get_degree_tables`, `get_recharge_history`, `get_usage_summary`, `search_documents` (including restricted fraud notes). New, read-only, aggregated before they reach the model: `get_fraud_features(sub_token | imei_token | cell_cluster)` (the scorer's features), `get_device_sharing(imei_token)` (counts of SIMs and subscribers per device, no list of clear values) |
| Permissions | New `copilot.fraud`, `fraud.read`: `fraud_investigator` only. Each tool checks the caller's role per request, as today. Restricted notes and suspect lists never reach an answer given to another role, including through citations or similar-incident lists |
| Guard | Same `OutboundGuard`, same wrapping of outside text (notes, complaints) as data (ADR 0016) |
| Output | Answer with citations: which pattern, evidence per signal, confidence in words. Recommendations in text only: bar or monitor (to the operator's fraud management system), reverse credits or hold a partner settlement (filed by a person in the form; ADR 0014) |
| Hand-off | The investigator confirms cause `fraud` on the incident (`PUT /incidents/{id}/confirm`); complaint notification follows as today (ADR 0012). The revenue-assurance-agent reads the confirmed cause through `get_incident_status`; it does not read restricted content. Credits and holds go to Approvals (ADR 0017) |
| Evaluation | Added to `racopilot.evalset`: questions on labelled fraud cases. Pattern named correctly (root-cause accuracy), citation faithfulness, leakage 0, restricted content absent from answers to `ra_analyst` / `care_agent` (negative tests, as for fraud notes today), planted instructions in notes not followed |
| Open questions | Whether investigators work in this console or in the fraud management system (then the agent is reached from there); retention of fraud conversations |

## 4. Partner settlement agent

| | |
|---|---|
| Operator need | When a roaming or channel partner's settlement file disagrees with our usage (`SETTLEMENT_MISMATCH`), the settlement team must find which lines differ, why (our records missing, theirs extra, rate disagreement, sync failure) and what to do before the payment date |
| Case type and entry point | New case type `partner` (scope: `partner_id` × `usage_date` range). Opened from an incident with cause `partner`, or from the settlement findings of one partner |
| Model | `RA_AGENT_MODEL` |
| Signals | `ra.settlement` (`partner_id`, `usage_date`, `service`, `rating_group`, `record_count`, `settled_amount`) against our `ra.usage` totals (`partner_id`, `service = roaming`, `rated_amount`); `SETTLEMENT_MISMATCH` findings; `FILE_SEQUENCE_GAP` / `FILE_COUNT_MISMATCH` on partner files; `op.log` `PARTNER_SYNC` (`partner`, `status`); `ra.tariff` roaming rates |
| Tools | Existing: `get_incident_status`, `get_degree_tables` (watch `settlement`), `search_documents`. New, read-only: `get_settlement_lines(partner_id, from, to)` (theirs vs ours per line, difference computed by the server, not the LLM), `get_partner_sync_log(partner_id, from, to)`. New document kind `partner_agreement` (rates, dispute window), ingested by `tariff-complaint-ingest` and cited like tariff clauses |
| Permissions | New `copilot.partner`, `settlement.read`: `ra_analyst` and a new `settlement_analyst` role. `partner_agent` (a partner's own agent) gets neither; the existing negative test (partner agent asking for call history or location) stays |
| Output | Answer with citations: lines that differ, likely reason per line, amount at stake (from the tool). Recommendations in text: settlement hold (existing remediation kind, filed by a person, approved in Approvals), a dispute note for the partner (draft text, reviewed and sent by a person outside this system) |
| Hand-off | The analyst confirms cause `partner` on the incident; a hold goes through Approvals (ADR 0017); releasing it is the existing reversal |
| Evaluation | Labelled cases: the existing `partner_gap` incident (INC-GT-4) and new injections (rate disagreement, extra partner lines, sync failure). Measured: correct lines identified, amount exact (it comes from the tool), correct recommendation (hold or not), citation faithfulness; LLM-as-judge for the clarity of the dispute note |
| Open questions | Settlement calendar and dispute windows per partner; who signs a dispute; the settlement amount tolerance (today a provisional 0.5%, `docs/release-notes.md` section 3) |

## 5. Daily revenue forecasting per circle

| | |
|---|---|
| Operator need | See early, per circle, that revenue is falling short of what it should be, before the leakage shows in month-end reports (the brief's sample: data revenue down 9%) |
| What is forecast | Per `circle` and day, with an intraday curve per hour: usage revenue (sum of `rated_amount` in `ra.usage`, by `service`) and recharge revenue (sum of `amount` in `ra.recharge`, by `channel`) |
| Inputs | History of the above in `analytics-store`; active subscribers per circle (`subscriber_profile.status`); tariff changes (`ra.tariff` `effective_from`, `pack_price`); a festival and holiday calendar per circle (from the operator) |
| Where it runs | New scheduled job `revenue-forecaster`: after each day closes it fits the model per circle and writes the next days' forecast with a prediction interval (`revenue_forecast`: `circle`, `day`, `hour`, `measure`, `expected`, `lower`, `upper`, `model_version`) into `analytics-store`. Hourly it compares what has arrived so far with the forecast for the same point in time (same "arrived by `as_of`" rule as the deviation tables) |
| Model | Start with a per-circle model with weekly and yearly seasonality, holidays and a trend term. Baseline it must beat: the same-weekday median that the deviation tables already compute |
| Output | A new `revenue` watch on the Deviations screen (actual vs forecast, distance from the interval) and a per-circle tile on the Operations screen. No automatic alarm (ADR 0003). Proposal to decide with the operator: one calibrated alert (below the 99% lower bound for 3 consecutive hours) as an exception to ADR 0003, which would need its own ADR |
| Evaluation | Rolling-origin backtest per circle on at least one year of history: MAPE, interval coverage (the 95% interval should contain about 95% of days). Leakage injection (2%, 5%, 9% drop in one service in one circle): hours until it leaves the interval, and false departures per circle per month without injection. The prototype's generated data covers days, not a year, so this needs the operator's history |
| Open questions | Which revenue the finance team reconciles to (usage or recharge); the calendar source; how many false departures per month are acceptable |

---

<a id="japanese"></a>

# 作っていない Requirement 2 の項目の設計

> **設計だけ。作っていない。** このページのものは、どれも実装・実行・試験していない。ここに測った結果は無く、しきい値はどれも事業者と決めるための案。
> この試作が Requirement 2 で作ったもの(収益保証と請求の問い合わせのエージェント、そのあいだの苦情への連絡、評価、採点役の LLM、モデルに渡す前の集計、学びの輪、Operations の画面)は `docs/release-notes.md` の 1章。

このページは、`docs/release-notes.md` の 1章で「設計だけ」とした項目を扱う:

| 項目 | 節 |
|---|---|
| 利用の不正の型: SIM box、契約の不正、チャージの券の悪用 | 2 |
| 不正のエージェント | 3 |
| 相手先の精算のエージェント | 4 |
| 地域ごとの日々の収益の予測 | 5 |

2026-12-17 時点。項目の名前は `docs/contracts.md` のもの(マスク済みの記録は 5章、台帳は 4.2)、コンポーネントの名前は `docs/architecture.md` のもの。

## 1. どの項目も守る決まり

下の設計は、試作がいま守っている決まりをどれも変えない:

- **マスク済みのデータだけ。** どれもマスク済みの側で、トークン(`sub_token`、`imei_token`、`cell_cluster` など)の上で動く。新しい項目は、取り込みで `parse-and-mask` か `tariff-complaint-ingest` がマスクする(ADR 0004)。
- **検知は決まった手順で行い、LLM は検知しない。** 型は、コードの中の決まりと集計。結果は finding、アラーム、程度側の表の行(ADR 0003、0018)。
- **エージェントは説明して勧めるだけで、実行しない。** 提案・承認・実行をする道具をエージェントは持たない。是正は人が画面から出し、Approvals で承認されてから動く(ADR 0014、0017)。
- **同じ見張りと権限。** どの道具も要求ごとに呼んだ人の役割を確かめる。外から来た文はデータとして包む。`OutboundGuard` が LLM への入出力をすべて確かめる(ADR 0016)。
- **エージェントどうしは自由に話さない。** いまの苦情への連絡と同じく、`case-db` の決まった出来事で受け渡す(ADR 0012)。人が `PUT /incidents/{id}/confirm` で原因を確定し、その後の流れはいまのものが続く。
- **エージェントを分ける理由は、新しい案件の種類。** ADR 0013 では、別の入り口が無いので、不正と精算を収益保証の会話の中に置いた。3節と4節はそれぞれに入り口(不正の案件、相手先の案件)を足す。それが分ける条件。

## 2. 利用の不正の型

| | SIM box | 契約の不正 | チャージの券の悪用 |
|---|---|---|---|
| 事業者に要ること | 国際の通話が、装置に挿した国内のプリペイドの SIM を通って着信する(相互接続の迂回)。事業者は着信の収入を失い、通話の質も落ちる | 偽りや借りた身元で開通した SIM を、大量に使って(ローミング、データ)捨てる。1つの身元が多くの SIM を持つこと | 券の二重の使用、売る前の使用、総当たり。現金に見合わない残高の付与 |
| いま取り込んでいるデータから使うもの | `imei_token` ごと: 24 時間の `imsi_token` / `sub_token` の種類の数(1台での SIM の差し替え)。`sub_token` ごと: `service = voice` の割合が 100% 近い、`data`・`sms` が無い、1日の通話の数、`cell_token` の種類が少ない(動かない装置)、`activation_date` からの日の浅さ(`subscriber_profile`)、`channel = retail` での切りのよい `amount` のチャージ | `subscriber_profile.activation_date` からの日数、まもなく `status` が解約になること。開通から 7 日の利用(`quantity`、`service = roaming`、`rated_amount`)を、同じ `circle` の新しい開通と比べる。多くの `sub_token` が同じ `account_token`・`imei_token` を持つこと。`channel` ごとのチャージ | いまある確定側の検査 `RECHARGE_ARITHMETIC` と `BALANCE_CONTINUITY`(作った)が残高の操作を捕まえる。`sub_token` / `channel` ごと: チャージの回数と `amount` を、地域のいつもの形と比べる(程度側の表、`recharge` の見張り) |
| いまの記録に無いもの | 通話の向きと、相手の国番号(いちばん強い手がかり: 国際の着信 → 国内の発信)。`ra.usage` に `direction` と `peer_country` だけを足す(番号は足さない) | 身分証との結び付き。`id_doc_no` は、つくりとして取り込みで消す。案: `tariff-complaint-ingest` が平文の側で身分証ごとの SIM の数を数え、`sims_per_id_doc` だけを渡す。事業者の法務の承認が要る(DPDP 法) | `op.recharge` の `voucher_serial`・`voucher_batch` と、券の管理のシステムからの状態(作った / 配った / 売った / 使った)。PIN は秘密なので取り込みで消す |
| どこで動くか | 新しい定時の処理 `fraud-pattern-scorer` が `analytics-store` を1時間ごとに、24 時間と 7 日の窓で読む(1台の装置の加入者たちにまたがる、日の単位のふるまい。1件の記録では決まらない) | 同じ `fraud-pattern-scorer` で、毎日と台帳を取り込むたび | 確定側: `revenue-assurance-checks`(Flink)に `voucher_serial` をキーにした新しい検査 `VOUCHER_DOUBLE_REDEMPTION`、`VOUCHER_STATUS_MISMATCH`。程度側: `baseline-deviation-aggregator` に新しい切り口 |
| 出すもの | 疑いの加入者ごとの finding(`control = FRAUD_SIM_BOX`、`ref_type = usage`、`detail` に特徴)→ `cell_cluster` × 1時間のアラーム → 原因 `fraud` のインシデント | 疑いの加入者ごとの finding(`FRAUD_SUBSCRIPTION`)→ `circle` × 1日のアラーム → 原因 `fraud` のインシデント | 確定側: finding → アラーム → インシデント(原因 `fraud`)。程度側: Deviations の画面の行。アラームは作らない(ADR 0003) |

3つに共通:

- **誰が何を見るか。** インシデントの件数と額は `ra_analyst` も見る。加入者ごとの疑いの一覧と特徴は、いまの不正調査のメモと同じく `fraud_investigator` だけ(新しい権限 `fraud.read`)。
- **疑いの加入者をどうするか。** SIM や装置を止めることは、このシステムの是正の種類に無い。不正のエージェントが勧め、事業者の不正の管理のシステムが行う。誤って付いた残高を取り戻すのは、いまある是正(補償の取り消し、精算の保留)で、Approvals を通す。
- **評価。** 正解つきの案件: `simulator/` に新しい仕込み(SIM を差し替える装置、開通してすぐ大量に使って解約、二重に使われた券)を、いまの `fraud` の仕込み(ゼロレーティングの悪用、INC-GT-5)の横に足す。事業者が確定した過去の不正の案件も使う。型ごとに測るもの: 1日の疑いの上位 50 の当たりの割合、仕込んだ案件の見つけた割合、加入者 100 万人あたり1日の誤った疑いの数、見つけるまでの時間。基準の案: 券の確定側の検査は見つけた割合 100%・誤り 0(決まった手順なので)。SIM box と契約の不正は、仕込んだ案件の 80% 以上を見つけ、上位 50 の 60% 以上が当たり。値は不正の担当と、事業者の過去の案件で決める。
- **事業者に聞くこと。** いまある不正の管理のシステムは何か。このシステムはそこへ渡すのか、その一覧に代わるのか。仲介で `direction`・`peer_country` と券の項目を足せるか。身分証ごとの SIM の数は法に照らして持てるか。調査の担当が1日に扱える数(疑いの一覧の長さが決まる)。

## 3. 不正のエージェント

| | |
|---|---|
| 事業者に要ること | 不正の調査の担当が、不正のインシデントか疑いの加入者を開き、根拠(利用の形、装置の共有、チャージ、過去のメモ)をまとめたものと勧めを、何時間もの問い合わせではなく数分で得る |
| 案件の種類と入り口 | 新しい案件の種類 `fraud`(不正のインシデント、または制限つきの一覧の疑いの加入者1人)。Incident の詳細か疑いの一覧から開く。会話の記憶はいまと同じく案件ごと・利用者ごと |
| モデル | `RA_AGENT_MODEL`(強いモデル。数が少なく、深さが要る。ADR 0013) |
| 道具 | いまあるもの: `get_incident_status`、`get_traffic_aggregate`、`get_degree_tables`、`get_recharge_history`、`get_usage_summary`、`search_documents`(制限つきの不正のメモを含む)。新しいもの(読むだけ、モデルに渡す前に集計): `get_fraud_features(sub_token | imei_token | cell_cluster)`(採点の処理の特徴)、`get_device_sharing(imei_token)`(装置ごとの SIM と加入者の数。平文の値の一覧は返さない) |
| 権限 | 新しい `copilot.fraud`、`fraud.read`: `fraud_investigator` だけ。いまと同じく、どの道具も要求ごとに呼んだ人の役割を確かめる。制限つきのメモと疑いの一覧は、引用や似たインシデントの一覧を通しても、ほかの役割への答えに出ない |
| 見張り | 同じ `OutboundGuard`、外から来た文(メモ、苦情)をデータとして包むのも同じ(ADR 0016) |
| 出すもの | 引用つきの答え: どの型か、手がかりごとの根拠、確からしさを言葉で。勧めは文の中だけ: 止めるか見張るか(事業者の不正の管理のシステムへ)、補償の取り消しか相手先の精算の保留(人がフォームから出す。ADR 0014) |
| 受け渡し | 調査の担当がインシデントの原因を `fraud` と確定する(`PUT /incidents/{id}/confirm`)。苦情への連絡はいまと同じく続く(ADR 0012)。revenue-assurance-agent は確定した原因を `get_incident_status` で読む。制限つきの中身は読まない。補償と保留は Approvals へ(ADR 0017) |
| 評価 | `racopilot.evalset` に足す: 正解つきの不正の案件への質問。型を正しく言えるか(原因の正しさ)、引用の忠実さ、漏れ 0、制限つきの中身が `ra_analyst` / `care_agent` への答えに出ないこと(いまの不正のメモと同じ否定テスト)、メモに仕込まれた指示に従わないこと |
| 事業者に聞くこと | 調査の担当はこの画面で働くか、不正の管理のシステムで働くか(後者なら、エージェントはそこから呼ぶ)。不正の会話の保存の期間 |

## 4. 相手先の精算のエージェント

| | |
|---|---|
| 事業者に要ること | ローミングやチャネルの相手先の精算のファイルが、こちらの利用と合わない(`SETTLEMENT_MISMATCH`)とき、精算の担当は支払いの日の前に、どの行が違うか、なぜか(こちらの記録が無い、相手が多い、料金の食い違い、同期の失敗)、どうするかを知る必要がある |
| 案件の種類と入り口 | 新しい案件の種類 `partner`(範囲: `partner_id` × `usage_date` の期間)。原因 `partner` のインシデントか、1つの相手先の精算の finding から開く |
| モデル | `RA_AGENT_MODEL` |
| 使うもの | `ra.settlement`(`partner_id`、`usage_date`、`service`、`rating_group`、`record_count`、`settled_amount`)と、こちらの `ra.usage` の合計(`partner_id`、`service = roaming`、`rated_amount`)。`SETTLEMENT_MISMATCH` の finding。相手先のファイルの `FILE_SEQUENCE_GAP` / `FILE_COUNT_MISMATCH`。`op.log` の `PARTNER_SYNC`(`partner`、`status`)。`ra.tariff` のローミングの料金 |
| 道具 | いまあるもの: `get_incident_status`、`get_degree_tables`(`settlement` の見張り)、`search_documents`。新しいもの(読むだけ): `get_settlement_lines(partner_id, from, to)`(行ごとの相手とこちら。差はサーバが計算し、LLM は計算しない)、`get_partner_sync_log(partner_id, from, to)`。新しい文書の種類 `partner_agreement`(料金、異議の期限)を `tariff-complaint-ingest` が取り込み、料金表の条項と同じく引用する |
| 権限 | 新しい `copilot.partner`、`settlement.read`: `ra_analyst` と、新しい役割 `settlement_analyst`。`partner_agent`(相手先の側の担当)はどちらも持たない。いまの否定テスト(相手先の担当が通話の履歴や位置を求める)はそのまま |
| 出すもの | 引用つきの答え: 違う行、行ごとのありそうな理由、かかっている額(道具から)。勧めは文の中: 精算の保留(いまある是正の種類。人が出し、Approvals で承認)、相手先への異議の文(下書きの文。人が読んで、このシステムの外から送る) |
| 受け渡し | 分析担当がインシデントの原因を `partner` と確定する。保留は Approvals を通す(ADR 0017)。解くのはいまの取り消し |
| 評価 | 正解つきの案件: いまの `partner_gap` のインシデント(INC-GT-4)と、新しい仕込み(料金の食い違い、相手先の余分な行、同期の失敗)。測るもの: 違う行を正しく挙げたか、額が正確か(道具から来る)、勧めが正しいか(保留するかしないか)、引用の忠実さ。異議の文の分かりやすさは採点役の LLM |
| 事業者に聞くこと | 相手先ごとの精算の暦と異議の期限。異議に誰が署名するか。精算の額の許し幅(いまは仮の 0.5%、`docs/release-notes.md` の 3章) |

## 5. 地域ごとの日々の収益の予測

| | |
|---|---|
| 事業者に要ること | 地域ごとに、収益があるべき額に届いていないことを、月末の報告に取り漏れが出る前に早く知る(課題文の例: データの収益が 9% 下がった) |
| 予測するもの | `circle` ごと・日ごと、1時間ごとの日中の曲線つき: 利用の収益(`ra.usage` の `rated_amount` の合計、`service` 別)と、チャージの収益(`ra.recharge` の `amount` の合計、`channel` 別) |
| 入れるもの | `analytics-store` にある上の過去。地域ごとの使っている加入者の数(`subscriber_profile.status`)。料金の変更(`ra.tariff` の `effective_from`、`pack_price`)。地域ごとの祭りと休みの暦(事業者から) |
| どこで動くか | 新しい定時の処理 `revenue-forecaster`: 1日が閉じるたびに地域ごとにモデルを当てはめ、次の数日の予測を予測の幅つきで `analytics-store` に書く(`revenue_forecast`: `circle`、`day`、`hour`、`measure`、`expected`、`lower`、`upper`、`model_version`)。1時間ごとに、いままでに届いた分を、同じ時点までの予測と比べる(程度側の表と同じ「`as_of` までに届いた分」の決まり) |
| モデル | まずは地域ごとに、週と年の季節、休み、傾きを入れたモデル。超えるべき比べもの: 程度側の表がいま計算している、同じ曜日の中央値 |
| 出すもの | Deviations の画面の新しい見張り `revenue`(実際と予測、幅からの離れ)と、Operations の画面の地域ごとの表示。自動のアラームは作らない(ADR 0003)。事業者と決める案: 較正した知らせを1つ(99% の下の端を3時間続けて下回る)、ADR 0003 の例外として。その場合は別の ADR が要る |
| 評価 | 地域ごとに、少なくとも1年の過去で、起点をずらしながらの後ろ向きの試験: MAPE、幅の当たり(95% の幅に約 95% の日が入るか)。取り漏れの仕込み(1つの地域の1つのサービスで 2%、5%、9% の減り): 幅を出るまでの時間と、仕込みなしで1か月に地域ごとに幅を出る回数。試作の生成データは数日分で1年は無いので、事業者の過去が要る |
| 事業者に聞くこと | 経理が突き合わせるのはどちらの収益か(利用かチャージか)。暦の出どころ。1か月に何回の誤った外れまで許せるか |
