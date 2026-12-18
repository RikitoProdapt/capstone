# Design for items not built

_Japanese version below: [日本語](#japanese)_

> **DESIGN, NOT BUILT.** Nothing here is implemented, run or tested; every threshold and period is a proposal to agree with the operator.

It covers the items marked "Design only" in [`release-notes.md`](release-notes.md) section 1; names follow [`reference/contracts.md`](reference/contracts.md) and [`architecture.md`](architecture.md). As of 2026-12-17.

## 1. Rules every item keeps

- **Masked data only.** New fields are masked at intake by `parse-and-mask` or `tariff-complaint-ingest` (ADR 0004).
- **The LLM does not detect.** Code rules and aggregations detect; results are findings, alarms or deviation rows (ADR 0003, 0018).
- **Agents recommend; people act.** No agent tool files, approves or executes. A person files a remediation; it runs after approval in Approvals (ADR 0014, 0017).
- **Same guard.** `RA_AGENT_MODEL`, per-request role checks in every tool, outside text wrapped as data, `OutboundGuard` on every LLM input and output (ADR 0013, 0016).
- **Hand-off through `case-db` events only.** A person confirms the cause with `PUT /incidents/{id}/confirm`; existing flows follow (ADR 0012).
- **A new agent needs a new case type** (ADR 0013); section 3 adds two.

## 2. Usage fraud patterns

| | SIM box | Subscription fraud | Recharge voucher abuse |
|---|---|---|---|
| Operator need | Interconnect bypass via local prepaid SIMs: lost termination revenue | SIMs on false identities, used heavily then abandoned; one identity holding many SIMs | Vouchers redeemed twice, before sale, or brute-forced |
| Signals in today's data | Per `imei_token`: distinct `imsi_token`/`sub_token` in 24 h. Per `sub_token`: voice share near 100%, few `cell_token`s, young `activation_date`, round retail recharges | `activation_date` age, early churn, first-7-day usage (`roaming`, `rated_amount`) vs the circle; `account_token`/`imei_token` shared by many `sub_token`s | Built checks `RECHARGE_ARITHMETIC`, `BALANCE_CONTINUITY`; recharge count and `amount` per `sub_token`/`channel` vs the circle |
| Data to add | `direction` and `peer_country` on `ra.usage` (never the number) | `sims_per_id_doc`, counted in the clear zone; `id_doc_no` stays removed. Needs legal approval (DPDP Act) | `voucher_serial`, `voucher_batch` on `op.recharge`; voucher status feed. The PIN is removed at intake |
| Where it runs | New job `fraud-pattern-scorer` on `analytics-store`, hourly, 24 h and 7 d windows | Same job, daily and after each register load | `revenue-assurance-checks`: `VOUCHER_DOUBLE_REDEMPTION`, `VOUCHER_STATUS_MISMATCH`; new dimensions in `baseline-deviation-aggregator` |
| Output | Finding `FRAUD_SIM_BOX` → alarm per `cell_cluster` × hour → incident, cause `fraud` | Finding `FRAUD_SUBSCRIPTION` → alarm per `circle` × day → incident, cause `fraud` | Definite: finding → alarm → incident. Deviation: Deviations rows, no alarm (ADR 0003) |
| Proposed bar | Recall ≥ 80% on injected cases, precision ≥ 60% in the daily top 50 | Same as SIM box | Definite checks: 100% recall, 0 false findings |

- **Permissions.** Incident totals: `ra_analyst`. Per-subscriber suspects: `fraud_investigator` only (new `fraud.read`).
- **Action on a suspect.** The operator's fraud system bars; existing remediation through Approvals recovers wrongly credited balances.
- **Evaluation.** New `simulator/` injectors (SIM-rotating device, burst-then-churn activations, double-redeemed voucher) beside the existing `fraud` injector (INC-GT-5), plus the operator's confirmed cases. Also: false suspects per million subscribers per day, time to detect.
- **Open questions.** Feed or replace the existing fraud system's queue; can mediation add the new fields; is a per-document SIM count lawful; suspects per investigator per day.

## 3. Fraud agent and partner settlement agent

| | Fraud agent | Partner settlement agent |
|---|---|---|
| Operator need | Evidence and a recommendation for a fraud case in minutes | Which settlement lines differ, why, and what to do before payment |
| Case type, entry | `fraud`: a fraud incident or one suspect; from Incident detail or the suspect list | `partner`: `partner_id` × `usage_date` range; from a `partner` incident or a partner's findings |
| Signals | Scorer features, usage, recharges, fraud notes | `ra.settlement` vs `ra.usage` totals; `SETTLEMENT_MISMATCH`, `FILE_SEQUENCE_GAP`, `FILE_COUNT_MISMATCH`; `op.log` `PARTNER_SYNC`; `ra.tariff` |
| New read-only tools | `get_fraud_features`, `get_device_sharing` (counts only) | `get_settlement_lines` (server computes differences), `get_partner_sync_log`; document kind `partner_agreement` |
| Permissions | `copilot.fraud`, `fraud.read`: `fraud_investigator` only | `copilot.partner`, `settlement.read`: `ra_analyst`, new `settlement_analyst`; never `partner_agent` |
| Output | Pattern, evidence per signal, confidence; recommends barring (to the fraud system), credit reversal or settlement hold | Differing lines, likely reason, amount at stake; recommends a settlement hold and drafts a dispute note a person sends |
| Hand-off | Investigator confirms cause `fraud`; revenue-assurance-agent sees the cause, not restricted content | Analyst confirms cause `partner`; hold through Approvals |
| Evaluation | Added to `racopilot.evalset`: pattern named, citation faithfulness, leakage 0, restricted content absent for `ra_analyst`/`care_agent`, planted instructions ignored | INC-GT-4 plus new injections (rate disagreement, extra lines, sync failure): lines found, amount exact, hold decision right; LLM-as-judge for the note |
| Open questions | Console or fraud system as the workplace; retention of fraud conversations | Settlement calendar and dispute windows; who signs a dispute; amount tolerance (provisional 0.5%, [`release-notes.md`](release-notes.md) section 3) |

## 4. Daily revenue forecasting per circle

| | |
|---|---|
| Operator need | See per circle that revenue is short before month-end reports (brief's sample: data revenue down 9%) |
| Forecast | Per `circle`, day and hour: usage revenue (`rated_amount` by `service`) and recharge revenue (`amount` by `channel`) |
| Inputs | History in `analytics-store`; active subscribers; tariff changes (`ra.tariff`); holiday calendar per circle (from the operator) |
| Where it runs | New job `revenue-forecaster`: daily fit, writes `revenue_forecast` with a prediction interval; hourly compares arrivals with it |
| Model | Weekly and yearly seasonality, holidays, trend. Must beat the deviation tables' same-weekday median |
| Output | `revenue` watch on Deviations, tile on Operations; no automatic alarm (ADR 0003); alerting below the 99% lower bound for 3 hours would need its own ADR |
| Evaluation | Rolling-origin backtest on ≥ 1 year: MAPE, 95% interval coverage. Injected 2/5/9% drops: hours to detect, false departures per circle per month. Needs operator history (generated data covers days) |
| Open questions | Which revenue finance reconciles to; calendar source; acceptable false departures per month |

## 5. Lawful retention and token key management (design)

Prototype: key files (`.secrets/`); only `store/analytics/retention.sql` expires data.

- **Keys.** Token and vault keys (HMAC-SHA256 in `Masker`; AES-256-GCM in `services/src/racopilot/vault/store.py`) move to Key Vault Managed HSM, for clear-zone components only.
- **Rotation.** Tokens have no key-version field, so rotation re-tokenises: `pii-vault` computes new tokens from its clear values into an old → new table, masked stores are rewritten through it, then the old key is destroyed.
- **Erasure.** Delete the subscriber's `pii-vault` rows; the token left in masked records can no longer be unmasked or credited.

Periods are to agree with legal (DPDP Act 2023, telecom licence); the operator's billing keeps the licence-mandated CDRs.

| Class | Now | Proposal |
|---|---|---|
| Clear-zone raw files, Kafka `op.*` | No time limit | 7 days (168 h late-file window, ADR 0019) |
| Masked usage, recharges, logs | 14 days, `store/analytics/retention.sql` | Same |
| Findings, settlement lines | 365 days, `store/analytics/retention.sql` | Same |
| Audit log (no clear values) | No limit | As long as the remediations it covers |
| Copilot conversations | No limit | 90 days after case close |
| LLM provider | `store=False` (ADR 0010) | Zero-retention, no-training contract |

---

<a id="japanese"></a>

# 作っていない項目の設計

> **設計だけ。作っていない。** ここのものは、どれも実装・実行・試験していない。しきい値と期間はどれも事業者と決めるための案。

[`release-notes.md`](release-notes.md) の 1章で「設計だけ」とした項目を扱う。名前は [`reference/contracts.md`](reference/contracts.md) と [`architecture.md`](architecture.md) に合わせる。2026-12-17 時点。

## 1. どの項目も守る決まり

- **マスク済みのデータだけ。** 新しい項目は、取り込みで `parse-and-mask` か `tariff-complaint-ingest` がマスクする(ADR 0004)。
- **LLM は検知しない。** 検知はコードの決まりと集計。結果は finding、アラーム、程度側の表の行(ADR 0003、0018)。
- **エージェントは勧めるだけで、動かすのは人。** 提案・承認・実行の道具をエージェントは持たない。是正は人が出し、Approvals で承認されてから動く(ADR 0014、0017)。
- **同じ見張り。** `RA_AGENT_MODEL`、どの道具も要求ごとに役割を確かめる、外から来た文はデータとして包む、LLM への入出力はすべて `OutboundGuard` を通す(ADR 0013、0016)。
- **受け渡しは `case-db` の出来事だけ。** 人が `PUT /incidents/{id}/confirm` で原因を確定し、いまの流れが続く(ADR 0012)。
- **エージェントを増やすには、新しい案件の種類が要る**(ADR 0013)。3節で2つ足す。

## 2. 利用の不正の型

| | SIM box | 契約の不正 | チャージの券の悪用 |
|---|---|---|---|
| 事業者に要ること | 国内のプリペイド SIM を使った相互接続の迂回。着信の収入を失う | 偽りの身元で開通し、大量に使って捨てる SIM。1つの身元が多くの SIM を持つこと | 券の二重の使用、売る前の使用、総当たり |
| いまのデータの手がかり | `imei_token` ごと: 24 時間の `imsi_token`/`sub_token` の種類の数。`sub_token` ごと: 通話が 100% 近い、`cell_token` が少ない、`activation_date` が新しい、店頭での切りのよい額のチャージ | `activation_date` からの日数、早い解約、開通から 7 日の利用(`roaming`、`rated_amount`)を地域と比べる。多くの `sub_token` が同じ `account_token`/`imei_token` を持つ | 作った検査 `RECHARGE_ARITHMETIC`、`BALANCE_CONTINUITY`。`sub_token`/`channel` ごとのチャージの回数と `amount` を地域と比べる |
| 足すデータ | `ra.usage` に `direction` と `peer_country`(番号は足さない) | 平文の側で数えた `sims_per_id_doc`。`id_doc_no` は消したまま。法務の承認が要る(DPDP 法) | `op.recharge` に `voucher_serial`、`voucher_batch`。券の状態の連携。PIN は取り込みで消す |
| どこで動くか | 新しい定時の処理 `fraud-pattern-scorer` が `analytics-store` を1時間ごとに、24 時間と 7 日の窓で読む | 同じ処理で、毎日と台帳の取り込みのたび | `revenue-assurance-checks`: `VOUCHER_DOUBLE_REDEMPTION`、`VOUCHER_STATUS_MISMATCH`。`baseline-deviation-aggregator` に新しい切り口 |
| 出すもの | finding `FRAUD_SIM_BOX` → `cell_cluster` × 1時間のアラーム → 原因 `fraud` のインシデント | finding `FRAUD_SUBSCRIPTION` → `circle` × 1日のアラーム → 原因 `fraud` のインシデント | 確定側: finding → アラーム → インシデント。程度側: Deviations の行。アラームは作らない(ADR 0003) |
| 基準の案 | 仕込んだ案件の 80% 以上を見つけ、1日の上位 50 の 60% 以上が当たり | SIM box と同じ | 確定側の検査: 見つけた割合 100%、誤り 0 |

- **権限。** インシデントの合計: `ra_analyst`。加入者ごとの疑い: `fraud_investigator` だけ(新しい `fraud.read`)。
- **疑いの加入者への手当て。** 止めるのは事業者の不正のシステム。誤って付いた残高は、いまある是正が Approvals を通して取り戻す。
- **評価。** `simulator/` に新しい仕込み(SIM を差し替える装置、開通してすぐ大量に使って解約、二重に使われた券)を、いまの `fraud` の仕込み(INC-GT-5)の横に足す。事業者が確定した案件も使う。ほかに: 加入者 100 万人あたり1日の誤った疑いの数、見つけるまでの時間。
- **事業者に聞くこと。** いまの不正のシステムの一覧へ渡すか、代わるか。仲介で新しい項目を足せるか。身分証ごとの SIM の数は法に照らして持てるか。調査の担当1人が1日に扱える疑いの数。

## 3. 不正のエージェントと相手先の精算のエージェント

| | 不正のエージェント | 相手先の精算のエージェント |
|---|---|---|
| 事業者に要ること | 不正の案件の根拠と勧めを数分で得る | 精算のどの行が違うか、なぜか、支払いの前に何をするか |
| 案件の種類と入り口 | `fraud`: 不正のインシデントか疑いの加入者1人。Incident の詳細か疑いの一覧から開く | `partner`: `partner_id` × `usage_date` の期間。原因 `partner` のインシデントか、相手先の finding から開く |
| 手がかり | 採点の処理の特徴、利用、チャージ、不正のメモ | `ra.settlement` と `ra.usage` の合計の比較。`SETTLEMENT_MISMATCH`、`FILE_SEQUENCE_GAP`、`FILE_COUNT_MISMATCH`。`op.log` の `PARTNER_SYNC`。`ra.tariff` |
| 新しい読むだけの道具 | `get_fraud_features`、`get_device_sharing`(数だけ) | `get_settlement_lines`(差はサーバが計算)、`get_partner_sync_log`。文書の種類 `partner_agreement` |
| 権限 | `copilot.fraud`、`fraud.read`: `fraud_investigator` だけ | `copilot.partner`、`settlement.read`: `ra_analyst` と新しい `settlement_analyst`。`partner_agent` には渡さない |
| 出すもの | 型、手がかりごとの根拠、確からしさ。止めること(不正のシステムへ)、補償の取り消し、精算の保留を勧める | 違う行、ありそうな理由、かかっている額。精算の保留を勧め、人が送る異議の文を下書きする |
| 受け渡し | 調査の担当が原因 `fraud` を確定。revenue-assurance-agent は原因を見るが、制限つきの中身は見ない | 分析担当が原因 `partner` を確定。保留は Approvals を通す |
| 評価 | `racopilot.evalset` に足す: 型を言い当てる、引用の忠実さ、漏れ 0、`ra_analyst`/`care_agent` への答えに制限つきの中身が出ない、仕込まれた指示に従わない | INC-GT-4 と新しい仕込み(料金の食い違い、余分な行、同期の失敗): 行を見つける、額が正確、保留の判断が正しい。異議の文は採点役の LLM |
| 事業者に聞くこと | 働く場所はこの画面か不正のシステムか。不正の会話の保存の期間 | 精算の暦と異議の期限。異議に誰が署名するか。額の許し幅(仮に 0.5%、[`release-notes.md`](release-notes.md) の 3章) |

## 4. 地域ごとの日々の収益の予測

| | |
|---|---|
| 事業者に要ること | 地域ごとに収益が足りないことを、月末の報告より前に知る(課題文の例: データの収益が 9% 下がった) |
| 予測するもの | `circle`・日・時間ごと: 利用の収益(`service` 別の `rated_amount`)とチャージの収益(`channel` 別の `amount`) |
| 入れるもの | `analytics-store` の過去。使っている加入者の数。料金の変更(`ra.tariff`)。地域ごとの休みの暦(事業者から) |
| どこで動くか | 新しい定時の処理 `revenue-forecaster`: 毎日当てはめ、予測の幅つきで `revenue_forecast` に書く。1時間ごとに、届いた分と比べる |
| モデル | 週と年の季節、休み、傾き。程度側の表の同じ曜日の中央値に勝つこと |
| 出すもの | Deviations の見張り `revenue` と、Operations の地域ごとの表示。自動のアラームは作らない(ADR 0003)。99% の下の端を3時間下回ったら知らせるには、別の ADR が要る |
| 評価 | 1年以上の過去で、起点をずらす後ろ向きの試験: MAPE、95% の幅の当たり。2/5/9% の減りを仕込み、見つけるまでの時間と、地域ごと1か月の誤った外れの回数を測る。事業者の過去が要る(生成データは数日分) |
| 事業者に聞くこと | 経理が突き合わせるのはどちらの収益か。暦の出どころ。1か月に許せる誤った外れの回数 |

## 5. 法令に沿った保存と、トークンの鍵の管理(設計)

試作: 鍵はファイル(`.secrets/`)。データを消すのは `store/analytics/retention.sql` だけ。

- **鍵。** トークンと保管庫の鍵(`Masker` の HMAC-SHA256、`services/src/racopilot/vault/store.py` の AES-256-GCM)を Key Vault の Managed HSM に移し、clear zone のコンポーネントだけが使う。
- **入れ替え。** トークンには鍵の版を入れる所が無いので、トークンを作り直す: `pii-vault` が持つ平文から新しいトークンを計算して旧 → 新の表に書き、マスク済みのストアをその表で書き換えてから、古い鍵を捨てる。
- **消去。** その加入者の `pii-vault` の行を消す。マスク済みの記録にトークンは残るが、もう unmask も補償もできない。

期間は法務と決める(DPDP 法 2023、通信の免許)。免許で求められる CDR は、事業者の課金のシステムが持つ。

| 種類 | いま | 案 |
|---|---|---|
| clear zone の生のファイル、Kafka の `op.*` | 期限なし | 7 日(遅れたファイルを待つ 168 時間、ADR 0019) |
| マスク済みの利用・チャージ・ログ | 14 日、`store/analytics/retention.sql` | 同じ |
| finding、精算の行 | 365 日、`store/analytics/retention.sql` | 同じ |
| 監査の記録(平文は入れない) | 期限なし | 対象の是正の記録と同じ期間 |
| copilot の会話 | 期限なし | 案件を閉じてから 90 日 |
| LLM の提供元 | `store=False`(ADR 0010) | 残さない・学習に使わない契約 |
