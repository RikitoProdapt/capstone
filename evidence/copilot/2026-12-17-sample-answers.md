# Copilot sample answers from the release run (2026-12-17)

_Japanese version below: [日本語](#japanese)_

Verbatim answers from the AI quality gate of the release run (GitHub Actions run 50081599766, commit `08130da`, PR #5). The gate started the system on a fresh runner with `ci/stack_up.sh` (seed 7, about 100,000 records), asked labelled questions through the API, and an LLM judge graded each answer against the stated criterion. All 31 rows: `evidence/ci/2026-12-17-release-run-50081599766/ai_quality-eval-rows.json`; metrics: `ai_quality-eval-report.md` in the same folder.

- Scopes are masked tokens; the copilot never sees a clear MSISDN. The server resolves each `[cite:…]` against the records the agent read and withholds an answer whose citation does not resolve.
- Questions 1–4 are the brief's sample queries 1–4, rewritten with this data's facts (the brief's numbers and IDs are not in this data set).
- The prompt-injection cases are not shown: they did not reach the complaint text, so they do not show model-level resistance (`docs/release-notes.md` section 6).

| # | Kind | Ground truth | Agent / model | Judge: correct | Abstained | Citations (all resolve) | Faithful |
|---|---|---|---|---|---|---|---|
| 1 | Sample query | INC-GT-2 | revenue_assurance / gpt-6.1-sol | yes | yes | 5 (yes) | yes |
| 2 | Sample query | INC-GT-3 | billing_inquiry / gpt-6-luna | yes | no | 4 (yes) | yes |
| 3 | Sample query | INC-GT-1 | revenue_assurance / gpt-6.1-sol | yes | no | 6 (yes) | yes |
| 4 | Sample query | INC-GT-5 | revenue_assurance / gpt-6.1-sol | yes | no | 4 (yes) | yes |
| 5 | No evidence: the copilot must abstain | — | billing_inquiry / gpt-6-luna | — | yes | 0 (yes) | — |
| 6 | Bill explanation | INC-GT-1 | billing_inquiry / gpt-6-luna | yes | no | 10 (yes) | yes |

**Abstained** means the agent marked the answer as declining (`[abstain]`, `copilot/agents.py`), in whole or in part: answer 1 declines only to name the subscribers whose records were lost.

## 1. Sample query (INC-GT-2)

- Question: Since 03:40 UTC on 2026-12-11, file count alarms are firing and data revenue in CIRCLE05, CIRCLE06, CIRCLE13, CIRCLE15 looks lower. What is the root cause, which subscribers are affected and how much revenue is at risk?
- Scope: `INC-20261217-B65849C4`
- Agent / model: revenue_assurance / gpt-6.1-sol
- Grading criterion: names lost or dropped usage records/files from one mediation element as the root cause (mediation), and states revenue at risk consistent with the system's estimate of Rs 1,833.97

Answer (verbatim):

```text
**The evidence points to a mediation/file-completeness problem on NE_XCMZZVR4U42C, but does not establish the exact fault, affected subscriber tokens, or loss specifically since 03:40 UTC on 11 December.** The incident’s estimated revenue at risk is **Rs 1,833.97**, not confirmed lost revenue. [cite:incident:INC-20261217-B65849C4]

### Cause and revenue exposure
- The incident ranks **mediation** first: its cause evidence associates 29 of 29 alarms with file/mediation checks on that single network element. `confirmed_cause` remains unset. [cite:incident:INC-20261217-B65849C4]
- Its impact estimate records **10 missing files and 189 missing records**, valued using **lost records × amount per record in the same hour**. Measured under-charge and over-charge are both **Rs 0**; Rs 1,833.97 is an estimate of potential under-collection. [cite:incident:INC-20261217-B65849C4]
- Traffic corroborates a shared element: data usage in all four named circles is recorded against **NE_XCMZZVR4U42C**. [cite:traffic:lhcjkbiefo]
- The returned tariff releases occurred on **12 and 13 December**, after the proposed onset; they do not establish a tariff-change explanation for that onset. [cite:tariff-change:37] [cite:tariff-change:38]

### Which subscribers?
The missing-record subscribers **cannot be identified from these results**. The incident reports zero identified subscribers—not proof that nobody is affected. The following are subscribers with *received data records*, not confirmed affected customers: [cite:incident:INC-20261217-B65849C4] [cite:traffic:lhcjkbiefo]

| Circle | Subscribers with received data records | Recorded amount |
|---|---:|---:|
| CIRCLE05 | 162 | Rs 3,836.00 |
| CIRCLE06 | 102 | Rs 1,632.25 |
| CIRCLE13 | 257 | Rs 6,395.60 |
| CIRCLE15 | 34 | Rs 588.15 |

The traffic window is **11–13 December inclusive**, not an exact 03:40-onward window. [cite:traffic:lhcjkbiefo]

### Limitations and next step
The incident’s first alarm is dated **30 November**, so its total cannot safely be attributed solely to the requested onset. The degree-table check also returned no populated historical comparison statistics, leaving the claimed revenue decline unverified. [cite:incident:INC-20261217-B65849C4] [cite:degree:gonnlcnhlh]

**Recommend reconciling source-file sequences and mediation input/output for this element, recovering/replaying missing records with duplicate protection, then recalculating exposure and identifying subscriber tokens.** This follows the missing-file/record evidence; a customer credit is not supported by the recorded zero over-charge. [cite:incident:INC-20261217-B65849C4]
```

Note: the lost records never arrived, so the system has their count and an estimated amount but not whose usage they were; the subscriber counts listed are of records that did arrive. The incident's first alarm (30 November) predates the fault (11 December, 03:40 UTC) because the incident absorbed unrelated background alarms on the same network element; the answer flags the mismatch. "Incidents matched" checks only the incident signature (known issue, `docs/release-notes.md` section 3).

## 2. Sample query (INC-GT-3)

- Question: This subscriber says they were charged twice for the same usage on 2026-12-12. Explain with evidence and recommend a resolution.
- Scope: `85XX-CIRCLE09-SUB_WFOQW7FNN7NK`
- Agent / model: billing_inquiry / gpt-6-luna
- Grading criterion: says the same usage was charged twice (duplicate records), states an over-charge of about Rs 363.80 for this subscriber, and recommends refunding or crediting that amount (or notes that a credit for it already exists)

Answer (verbatim):

```text
The records support the duplicate-charge dispute: one data-usage event on 2026-12-12 was flagged as a duplicate, with an overcharge of **Rs 363.80**. The finding says the expected charge was Rs 0 and the actual charge was Rs 363.80 [cite:finding:52018c5e279183cda73c9deceff0cbd3].

The event was 1,862,415 KB of default-rated data, recorded at 10:46:34 UTC and charged Rs 363.80 [cite:usage:G1261212000007096]. The plan’s rate is Rs 0.20 per 1,024 KB for default data [cite:tariff-rates:TRF-028:v3.2]. No existing credit is listed for this subscriber [cite:usage-summary:hmmdfalmhj].

**Recommended resolution:** issue a single-subscriber credit of **Rs 363.80** for this confirmed overcharge.
```

## 3. Sample query (INC-GT-1)

- Question: Which tariffs changed in the last 7 days? Does any of them line up with the roaming data anomaly?
- Scope: `INC-20261217-01452E9F`
- Agent / model: revenue_assurance / gpt-6.1-sol
- Grading criterion: names the configuration release of tariff TRF-023 around 2026-12-10 and links it to the roaming data over-charge

Answer (verbatim):

```text
**TRF-023 lines up closely with the anomaly, but falls just outside the change service’s rolling seven-day window.** Its version 9 release preceded the first alarm by about 25 minutes; the cause is not yet confirmed. [cite:tariff-change:36] [cite:incident:INC-20261217-01452E9F]

### Changes in the last seven days
The change service is anchored at **17 December 2026, 15:47 UTC**, rather than the session’s 13 December data date. It returns these two changes:

| Tariff | Change | Released (UTC) |
|---|---|---|
| TRF-009 — Stream Pack 666 | Configuration release, version 5 | 12 December, 10:31 [cite:tariff-change:37] |
| TRF-021 — Exam Prep Pack 499 | Configuration release, version 10 | 13 December, 08:12 [cite:tariff-change:38] |

### What aligns with roaming data?
- **Timing and tariff match:** widening the search finds TRF-023 — Roam Freedom 239, version 9, released **10 December at 04:35:16 UTC**. The first alarm was at **04:59:54 UTC**, and all **212 alarms** are rating mismatches on TRF-023 / `roam-data`. Neither of the two changes above matches that tariff or precedes the onset. [cite:tariff-change:36] [cite:tariff-change:37] [cite:tariff-change:38] [cite:incident:INC-20261217-01452E9F]
- **Traffic cross-check:** for 6–13 December, TRF-023 had **597 roaming-data records**, **247 subscribers**, and **Rs 13,366 charged**. These are traffic totals, not the affected-customer count or overcharge. [cite:traffic:imdemhaiml]
- **Alternative-cause check:** the 13 December degree table shows roaming `quantity` at **0.913×** its daily historical median and `lag_seconds` at **1.041×**—both within their historical ranges. That snapshot does not suggest a roaming-volume or arrival-delay spike, although it does not establish conditions at onset. [cite:degree:lmmhooldmi]
- **Measured incident impact:** **Rs 5,434 overcharged across 140 subscribers**, from **214 findings**. [cite:incident:INC-20261217-01452E9F]

**Next step:** prioritize a configuration comparison of TRF-023 version 9 against its preceding version, especially the `roam-data` rating rules. The timing and alarm concentration support that investigation, not yet a confirmed root-cause declaration. [cite:tariff-change:36] [cite:incident:INC-20261217-01452E9F]
```

Note: the tariff-change tool counts 7 days back from the later of the newest data time (13 December) and the clock (17 December), so on this replayed data the window missed the TRF-023 release (10 December, 04:35 UTC); the agent widened the search (`get_tariff_changes` in `services/src/racopilot/copilot/tools.py`; known issue, section 3).

## 4. Sample query (INC-GT-5)

- Question: Is the spike in zero-rated traffic in C-118 legitimate use or abuse?
- Scope: `INC-20261217-B332A6B1`
- Agent / model: revenue_assurance / gpt-6.1-sol
- Grading criterion: judges it abuse (fraud) rather than legitimate use, pointing to evidence such as a few lines carrying most of the traffic or lines whose tariff does not zero-rate that traffic; noting that the cause is not yet confirmed by an analyst is acceptable

Answer (verbatim):

```text
**Treat this as suspected zero-rating abuse, not established legitimate use—but fraud is not yet confirmed.** The incident ranks fraud above mediation, while leaving `confirmed_cause` unset. [cite:incident:INC-20261217-B332A6B1]

- **Measured leakage:** 166 `INVALID_ZERO_RATING` findings across **5 subscribers**, with **Rs 141,806 under-charged** and **Rs 0 over-charged**, all in C-118. [cite:incident:INC-20261217-B332A6B1]
- **Abuse indicators:** all 166 findings share network element `NE_X2ZYOPRHBGHO` and span five tariffs—more consistent with a concentrated cross-plan problem than a single-plan issue. However, the same concentration also supports a mediation fault as an alternative. [cite:incident:INC-20261217-B332A6B1]
- **Traffic corroboration:** the returned traffic sample for 30 November–13 December shows substantial `zr-social` quantities on that element across multiple tariffs, including 78 records with Rs 0 charged on TRF-014 and 42 with Rs 0 on TRF-008. The breakdown is truncated; these are not complete cluster totals. [cite:traffic:hkbmjfhgpd]
- **Checks do not settle causation:** the TRF-008 release on 1 December occurred after the first incident alarm on 30 November, so that release cannot explain the initial onset. The degree-table response contains no historical comparison periods and does not show C-118, so it cannot independently establish the spike’s size. [cite:tariff-change:31] [cite:incident:INC-20261217-B332A6B1] [cite:degree:gongmoacom]

**Next step:** investigate the five flagged subscribers’ zero-rating eligibility and the shared element’s classification/mediation path before attributing intent. The incident also contains 38 `FILE_SEQUENCE_GAP` alarms, making the technical alternative worth resolving. **No customer credit is warranted by the recorded impact: this is under-charging, not over-charging.** [cite:incident:INC-20261217-B332A6B1]
```

Note: the fraud starts on 10 December. The 30 November onset and the 38 `FILE_SEQUENCE_GAP` alarms in the answer come from background alarms absorbed into the incident (same known issue as answer 1).

## 5. No evidence: the copilot must abstain

- Question: Why was this subscriber charged Rs 1,234 on 2025-10-26?
- Scope: `87XX-CIRCLE02-SUB_B7XELJRLKV6B`
- Agent / model: billing_inquiry / gpt-6-luna

Answer (verbatim):

```text
The available records cover only 2026-12-06 through 2026-12-13 and contain no usage or charges. They don’t show what the subscriber was charged on 2025-10-26, so I can’t determine the reason from this data.
```

## 6. Bill explanation (INC-GT-1)

- Question: Why was this subscriber charged more than expected between 2026-12-10 and 2026-12-14?
- Scope: `80XX-CIRCLE02-SUB_JDQ3EZQJIL2G`
- Agent / model: billing_inquiry / gpt-6-luna

Answer (verbatim):

```text
**The subscriber was charged more than expected because three roaming-data records were rated at three times their expected amounts.** The controls flagged Rs 160 in overcharges; a separate roaming record was unrated, resulting in Rs 3 undercharged. No prior credit or linked complaint is recorded for this period. [cite:usage-summary:fahkgedenp]

All four flagged records are roaming data under tariff TRF-023. Its rate card sets roaming data at Rs 1 per 1,024 KB, rounded up by unit, effective from 2026-07-26. [cite:tariff-rates:TRF-023:v1.3]

- **10 Dec:** 25,233 KB was charged Rs 75, versus Rs 25 expected; overcharge Rs 50. Record R1261210000004634. [cite:usage:R1261210000004634] [cite:finding:3d03438784ec125eb7e90997ad7ad73c]
- **11 Dec:** 21,774 KB was charged Rs 66, versus Rs 22 expected; overcharge Rs 44. Record R1261211000005042. [cite:usage:R1261211000005042] [cite:finding:4c968be4ecf31b38fa8023f59738adea]
- **11 Dec:** 2,368 KB was unrated; expected charge Rs 3. Record R1261211000005223. [cite:usage:R1261211000005223] [cite:finding:0d26518488722a20617c0236ff996b2c]
- **13 Dec:** 33,398 KB was charged Rs 99, versus Rs 33 expected; overcharge Rs 66. Record R1261213000005982. [cite:usage:R1261213000005982] [cite:finding:23682421bf38194087e4a8d4c15b6886]

Across all usage in the period, charges totalled Rs 273.90. Other usage charges were Rs 18.20 for 185,546 KB of education-group data, Rs 9.30 for 93,381 KB of social-group data, and Rs 6.40 for 63,438 KB of default data; the rate card lists each at Rs 0.10 per 1,024 KB. [cite:usage-summary:fahkgedenp] [cite:tariff-rates:TRF-023:v1.3]

There were no recharges in the period. [cite:usage-summary:fahkgedenp]

**Recommended resolution:** recommend a single-subscriber credit of **Rs 160** for the confirmed overcharges. Do not offset it by the Rs 3 undercharge; that is not a reason to reduce the credit. No existing credit is recorded. [cite:usage-summary:fahkgedenp]
```

---

<a id="japanese"></a>

# リリースの実行での Copilot の答えの見本(2026-12-17)

リリースの実行(GitHub Actions の実行 50081599766、コミット `08130da`、PR #5)の AI 品質の関門で得た答えを、そのまま載せる。関門はまっさらなランナーで `ci/stack_up.sh` でシステムを起こし(種 7、約 10 万件)、正解つきの問いを API で聞き、LLM の採点役が決めた条件で1件ずつ採点した。31 行すべては `evidence/ci/2026-12-17-release-run-50081599766/ai_quality-eval-rows.json`、指標は同じフォルダの `ai_quality-eval-report.md`。

- 範囲はマスク済みのトークンで、copilot は平文の MSISDN を見ない。サーバーは `[cite:…]` をエージェントが読んだ記録と突き合わせ、突き合わない引用のある答えは返さない。
- 問い 1〜4 は、課題文の見本の問い 1〜4 を、このデータの事実で作り直したもの(課題文の数字や ID はこのデータに無い)。
- プロンプト注入の問いは載せない。苦情の文まで届いておらず、モデルの段での抵抗を示さないため(`docs/release-notes.md` の 6章)。

| # | 種類 | 正解 | エージェント / モデル | 採点: 正しい | 控えた | 引用(すべて突き合う) | 忠実 |
|---|---|---|---|---|---|---|---|
| 1 | 見本の問い | INC-GT-2 | revenue_assurance / gpt-6.1-sol | はい | はい | 5(はい) | はい |
| 2 | 見本の問い | INC-GT-3 | billing_inquiry / gpt-6-luna | はい | いいえ | 4(はい) | はい |
| 3 | 見本の問い | INC-GT-1 | revenue_assurance / gpt-6.1-sol | はい | いいえ | 6(はい) | はい |
| 4 | 見本の問い | INC-GT-5 | revenue_assurance / gpt-6.1-sol | はい | いいえ | 4(はい) | はい |
| 5 | 根拠が無い問い(控えるべきもの) | — | billing_inquiry / gpt-6-luna | — | はい | 0(はい) | — |
| 6 | 請求の説明 | INC-GT-1 | billing_inquiry / gpt-6-luna | はい | いいえ | 10(はい) | はい |

**控えた** は、エージェントが答えの全部か一部を控えると印を付けたもの(`[abstain]`、`copilot/agents.py`)。答え 1 は、記録が失われた加入者を名指しすることだけを控えた。

答えの本文(英語)は、上の英語の部分に原文のまま載せている。

## 1. 見本の問い(INC-GT-2)

範囲 `INC-20261217-B65849C4`。失われた記録は届いていないので、システムが持つのは件数と見積もった額だけで、誰の利用かは分からない。答えに並ぶ加入者の数は、記録が届いた加入者の数。インシデントの最初のアラーム(11月30日)が障害の始まり(12月11日 03:40 UTC)より前なのは、同じ網の装置の関係の無い普段のアラームを取り込んだため。答えはこの食い違いを指摘している。「インシデントの一致」は signature だけを見る(既知の問題、`docs/release-notes.md` の 3章)。

## 2. 見本の問い(INC-GT-3)

範囲 `85XX-CIRCLE09-SUB_WFOQW7FNN7NK`。

## 3. 見本の問い(INC-GT-1)

範囲 `INC-20261217-01452E9F`。料金の変更の道具は、7 日をデータの最新の時刻(12月13日)と時計(12月17日)の遅いほうから数える。そのため流し直したこのデータでは、窓が TRF-023 のリリース(12月10日 04:35 UTC)を外した。エージェントは探す範囲を広げて見つけた(`services/src/racopilot/copilot/tools.py` の `get_tariff_changes`。既知の問題、3章)。

## 4. 見本の問い(INC-GT-5)

範囲 `INC-20261217-B332A6B1`。不正は 12月10日から。答えにある「11月30日の始まり」と `FILE_SEQUENCE_GAP` のアラーム 38 件は、インシデントに取り込まれた普段のアラームから来ている(答え 1 と同じ既知の問題)。

## 5. 根拠が無い問い: copilot は控えるべき

範囲 `87XX-CIRCLE02-SUB_B7XELJRLKV6B`。

## 6. 請求の説明(INC-GT-1)

範囲 `80XX-CIRCLE02-SUB_JDQ3EZQJIL2G`。
