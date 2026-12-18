# Market position, goals and KPIs

_Japanese version below: [日本語](#japanese)_

Value against manual work and existing products, as time saved → days → money. Assumptions are stated and to be re-checked with the operator.

## 1. Against current practice and products

| | Manual work today (the brief) | Existing RA products (Subex, Mobileum, Amdocs) | This system |
|---|---|---|---|
| Detection | After days | Predefined checks and alarms | Every record on arrival |
| Cause and impact | Manual search across files | Left to people | Incidents with ranked causes, affected subscribers and amounts |
| Explanation | Agents read records | Some have an explaining AI or copilot | Cites records and tariff clauses; uncited claims dropped |
| Remediation | Weak controls | Separately in the OCS | Role limits, second approval, idempotent batch, reconciliation, audited |
| Subscriber data | Clear to staff | Varies | Tokenized at intake; never clear in LLM, indexes, logs; audited unmask |

**Difference:** detection to remediation is one flow, and no stage lets clear subscriber data out. **Weakness:** vendors have far more check types; the existing 150 checks migrate step by step (ADR 0008).

## 2. Money at stake

### Assumptions

| Item | Value | Source |
|---|---|---|
| Subscribers | 50 million prepaid | The brief |
| ARPU | 220 rupees/month | Q2 FY27: Airtel 271, Jio 218.8, Vi 180 |
| Annual revenue | ~132 billion rupees | 50 million × 220 × 12 |
| Leakage | 1.5–1.9% (~2.0–2.5 billion rupees/year) | TM Forum surveys, self-reported |
| Time to notice and stop | 3 days → half a day | Brief's "for days" taken as 3; half a day is the target |
| RA investigation per case | 2 → 0.5 person-days | Assumption |

### One incident (sample question 1: data revenue down 9% in 4 circles)

- Daily revenue: 50 million × 220 ÷ 30 ≈ 367 million rupees
- 4 of 22 circles: 367 million × 4 ÷ 22 ≈ 67 million rupees a day
- 9% of that: **~6 million rupees a day** under-charged
- **Upper bound:** all revenue there treated as data, spread evenly across circles
- Stopping 2.5 days sooner saves **~15 million rupees per incident** (also an upper bound)

For over-charging (sample question 5: 4.1 million rupees), the refund is owed anyway; stopping sooner limits new victims, complaints and TRAI exposure.

The copilot's LLM cost is ~$2,200 a month (`docs/capacity-cost.md`). Savings depend on the assumptions: confirm the operator's time to stop and incidents per year.

## 3. KPIs

| KPI | Now (assumed) | Target | Measured where |
|---|---|---|---|
| Time to detect (first affected record → incident) | Days | Minutes (to agree) | Operations screen, "Time to detect · p50 / p95" |
| Alarm → incident | Manual | ≤ 5 minutes (the brief) | `GET /ops/metrics`; VM: median 108 s, P95 211 s, 1.5% over 5 min (`evidence/detection/2026-12-17-vm-alarm-to-incident.md`) |
| Time to stop (incident → remediation) | 3 days | Half a day | Remediation timestamps |
| Leakage recovered | Not measured | Reported monthly | Operations screen, "Leakage stopped", "Credits paid" |
| RA investigation per case | 2 person-days | 0.5 person-days | With the operator |
| Remediation controls | Weak | 0 unapproved executions; all audited | Audit log |

## Sources

- TM Forum 2017/18: https://www.tmforum.org/wp-content/uploads/2018/03/TMF_Revenue-Assurance_Survey_201718_v1_1.pdf
- TM Forum 2019/20, via Ericsson: https://www.ericsson.com/en/blog/2020/9/an-ai-use-case-for-reducing-revenue-leakages
- Subex: https://www.subex.com/revenue-assurance/
- Amdocs, via Omdia 2025: https://pages.netcracker.com/rs/937-BYM-547/images/omdia_telecom_billing_market_radar_2025_Netcracker.pdf
- ARPU Q2 FY27: Communications Today, December 2026
- TRAI excess billing (draft, 2023): https://www.trai.gov.in/sites/default/files/Draft_Regulation_24022023_0.pdf

---

<a id="japanese"></a>

# 市場での位置づけと、目標・KPI

手作業と既存の製品に比べた価値を、減らせる時間 → 日数 → 金額で示す。仮定は明示し、事業者と確かめ直す。

## 1. いまのやり方と製品に比べて

| | いまの手作業(課題文) | 既存の収益保証の製品(Subex、Mobileum、Amdocs) | このシステム |
|---|---|---|---|
| 検知 | 何日も後 | 決めた検査とアラーム | 届いた記録すべてをその場で |
| 原因と影響 | ファイルを手で探す | 人に任される | インシデントに、原因の順位、影響を受けた加入者と金額 |
| 説明 | 窓口の担当が記録を読む | 説明の AI や copilot を持つものもある | 記録と料金表の条項を引用する。引用の無い主張は捨てる |
| 是正 | 統制が弱い | 課金システムの側で別に | 役割ごとの上限、2人目の承認、冪等なバッチ、突き合わせ、監査 |
| 加入者のデータ | 担当者に平文 | 製品による | 取り込みでトークンにする。LLM・索引・ログに平文を出さない。unmask は監査に残る |

**違い:** 検知から是正までが1本の流れで、どの段でも加入者のデータを平文で外に出さない。**弱み:** 大手の製品は検査の種類がずっと多い。既存の 150 種類は順に移す(ADR 0008)。

## 2. かかっている金額

### 置いた仮定

| 項目 | 値 | 出どころ |
|---|---|---|
| 加入者 | 5,000 万(プリペイド) | 課題文 |
| ARPU | 月 220 ルピー | Q2 FY27:Airtel 271、Jio 218.8、Vi 180 |
| 年の収益 | 約 1,320 億ルピー | 5,000 万 × 220 × 12 |
| 漏れ | 1.5〜1.9%(年に約 20〜25 億ルピー) | TM Forum の調査。自己申告 |
| 気づいて止めるまで | 3 日 → 半日 | 課題文の「何日も」を 3 日と置いた。半日は目標 |
| 分析担当の1件あたりの調査 | 2 → 0.5 人日 | 仮定 |

### インシデント1件(サンプル問い1:4 つのサークルでデータの収益が 9% 減った)

- 1日の収益:5,000 万 × 220 ÷ 30 ≈ 3.67 億ルピー
- 22 サークルのうち 4 つ:3.67 億 × 4 ÷ 22 ≈ 1日 約 6,700 万ルピー
- その 9%:1日 **約 600 万ルピー** の取り漏れ
- **上限:** そこの収益をすべてデータとみなし、サークルに均等に分かれると置いた
- 2.5 日早く止めれば、**1件で約 1,500 万ルピー** を守れる(これも上限)

取りすぎ(サンプル問い5:410 万ルピー)では、返金はどのみち返す額。早く止めれば、新たな対象、苦情、TRAI への対応を抑えられる。

copilot の LLM の費用は1か月 約 $2,200(`docs/capacity-cost.md`)。守れる金額は仮定で変わる。事業者のいまの止めるまでの時間と、年のインシデントの件数を確かめる。

## 3. KPI

| KPI | いま(仮定) | 目標 | どこで測るか |
|---|---|---|---|
| 検知までの時間(影響を受けた最初の記録 → インシデント) | 日単位 | 分単位(事業者と決める) | Operations の画面の「Time to detect · p50 / p95」 |
| アラーム → インシデント | 手でまとめる | 5 分以内(課題文) | `GET /ops/metrics`。VM で中央値 108 秒、P95 211 秒、5 分を超えたのは 1.5%(`evidence/detection/2026-12-17-vm-alarm-to-incident.md`) |
| 止めるまでの時間(インシデント → 是正) | 3 日 | 半日 | 是正の時刻 |
| 取り戻した漏れ | 測っていない | 月ごとに報告 | Operations の画面の「Leakage stopped」「Credits paid」 |
| 分析担当1件あたりの調査 | 2 人日 | 0.5 人日 | 事業者と一緒に測る |
| 是正の統制 | 弱い | 承認の無い実行 0 件。全件を監査に残す | 監査の記録 |

## 出典

- TM Forum 2017/18: https://www.tmforum.org/wp-content/uploads/2018/03/TMF_Revenue-Assurance_Survey_201718_v1_1.pdf
- TM Forum 2019/20(Ericsson 経由): https://www.ericsson.com/en/blog/2020/9/an-ai-use-case-for-reducing-revenue-leakages
- Subex: https://www.subex.com/revenue-assurance/
- Amdocs(Omdia 2025 経由): https://pages.netcracker.com/rs/937-BYM-547/images/omdia_telecom_billing_market_radar_2025_Netcracker.pdf
- ARPU、Q2 FY27:Communications Today、2026 年 12 月
- TRAI の過大請求(案、2023): https://www.trai.gov.in/sites/default/files/Draft_Regulation_24022023_0.pdf
