# Market position, goals and KPIs

_Japanese version below: [日本語](#japanese)_

Where this system stands against current practice and existing products, and why it is worth it, shown as time saved → days → money.
The numbers here come from public sources and from the assumptions in this proposal. The assumptions are shown in the tables and are to be re-checked with the operator.

## 1. The current way of working and existing products

| | Current manual work (the brief) | Existing revenue assurance products | This system |
|---|---|---|---|
| Main examples | RA analysts manually cross-check CDR files, recharge records, tariff PDFs and complaint tickets | Subex (revenue assurance; also offers an LLM investigation copilot), Mobileum, Amdocs (GenAI agent that explains bills), and others | Checks records on arrival, groups them into incidents, and the copilot explains them with evidence |
| Detection | Takes days to notice (the brief: leakage continues "for days") | Runs predefined checks and raises alarms and dashboards | Checks every record as it arrives |
| Cause and impact | People search across separate screens and files | Alarms and dashboards exist, but narrowing down the cause across them is left to people | Groups alarms by location (tariff, network element, region, partner), ranks candidate causes, and computes the affected subscribers and amounts |
| Explanation | Contact centre agents read the records and explain to the subscriber | Some products have an AI that explains bills | Explains by citing usage, rating and recharge records and tariff clauses. Claims without a citation are dropped |
| Remediation | Weak controls on balance corrections (the brief) | Remediation is done separately on the online charging system (OCS) side | Proposal → per-role limits → second approval → idempotent batch execution → reconciliation. Everything is kept in the audit log |
| Subscriber data | Staff see it in clear (unmasked) form | Depends on the product | Tokenized at ingestion. No clear data goes to the LLM, indexes or logs. Only authorized people can unmask, and it is recorded |

The difference from existing products in one sentence: **detection through remediation is one continuous flow, and no stage lets clear subscriber data out.**
Large vendors' products have many more check types. This system assumes the existing 150 checks are migrated step by step (ADR 0008); we state this as a weakness.

## 2. Goals and KPIs

### Assumptions

| Item | Value | Source |
|---|---|---|
| Subscribers | 50 million (prepaid) | The brief |
| Average monthly revenue per user (ARPU) | 220 rupees | Q2 FY27 ARPU of India's three large operators: Airtel 271, Jio 218.8, Vi 180 rupees (Communications Today, December 2026); close to Jio's value |
| Annual revenue | About 132 billion rupees (50 million × 220 × 12) | Calculated from the above |
| Revenue leakage | 1.5–1.9% of revenue (about 2.0–2.5 billion rupees a year) | TM Forum revenue assurance surveys (1.9% in 2017/18, 1.5% in 2019/20). Self-reported estimates |
| Current time to notice and stop | 3 days | Assumption: "for days" in the brief, taken as 3 days |
| Time to notice and stop with this system | Half a day | Target. Detection and incident within 5 minutes (the brief). Confirming and approving a tariff rollback takes people's time, so we assume half a day |
| RA analyst investigation per case | Now 2 person-days → 0.5 person-days | Assumption. Grouping, ranking and impact calculation replace most of the manual cross-checking time |

### Money at stake in one incident (example: sample question 1 in the brief)

For "data revenue dropped 9% in 4 circles":

- Daily revenue: 50 million × 220 ÷ 30 ≈ 367 million rupees
- 4 of 22 circles affected: 367 million × 4 ÷ 22 ≈ 67 million rupees a day
- A 9% drop is under-charging of **about 6 million rupees** a day (the figure in the presentation)
- This is an upper bound: it treats all revenue in those circles as data revenue, and assumes revenue is spread evenly across the 22 circles
- Cutting time to stop from 3 days to half a day saves 2.5 days = **about 15 million rupees per incident** (also an upper bound)

For over-charging (sample question 5: 50 rupees for 82,000 subscribers), the refund of 4.1 million rupees itself does not change (it is owed).
What changes is how many days the over-charging continues (each day adds subscribers and refunds), the number of complaints reaching the contact centre, and the regulatory response (TRAI requires
correction of excess billing and refunds).

### KPIs (watched every day in operation)

| KPI | Now (assumed) | Target | Where this system measures it |
|---|---|---|---|
| Time to detect (first affected record → incident opened) | Days | Minutes (value to be agreed with the operator) | "Time to detect · p50 / p95" on the Operations screen |
| Alarm → incident | People group them by hand | Within 5 minutes (the brief) | `alarm_to_incident_seconds` in `GET /ops/metrics` (not shown on a screen). On the VM: median 108 s, P95 211 s, 88 of 6,006 alarms (1.5%) over 5 minutes (`evidence/detection/2026-12-17-vm-alarm-to-incident.md`) |
| Time to stop (incident → remediation executed) | 3 days | Half a day | Timestamps of remediation states (proposed → approved → executed) |
| Leakage amount recovered | Not measured | Reported monthly | "Leakage stopped" and "Credits paid" on the Operations screen |
| RA analyst investigation time per case | 2 person-days | 0.5 person-days | Measured with the operator (this system alone cannot measure it) |
| Remediation controls | Weak | 0 executions without approval; audit log for every case | Audit log |

### Comparison with cost

- Copilot LLM cost and production-scale machine count: `docs/capacity-cost.md` (about $0.001 per billing inquiry and about $0.026 per revenue-assurance investigation;
  about $2,200 a month if 400 people ask 30 questions a day with 80% billing inquiries, an assumption)
- The amount saved by one incident in the example above (about 15 million rupees, an upper bound) far exceeds the annual LLM cost. However, the amount saved depends heavily on the assumptions.
  Confirm the operator's current "time to stop" and the number of incidents per year, and redo the numbers

## Sources

- TM Forum Revenue Assurance Survey Report 2017/18: https://www.tmforum.org/wp-content/uploads/2018/03/TMF_Revenue-Assurance_Survey_201718_v1_1.pdf
- Ericsson (cites 1.5% from TM Forum 2019/20): https://www.ericsson.com/en/blog/2020/9/an-ai-use-case-for-reducing-revenue-leakages
- Subex revenue assurance (LLM investigation copilot): https://www.subex.com/revenue-assurance/
- Omdia telecom billing market radar 2025 (Amdocs GenAI agent that explains bills): https://pages.netcracker.com/rs/937-BYM-547/images/omdia_telecom_billing_market_radar_2025_Netcracker.pdf
- ARPU in India, Q2 FY27 (Airtel 271, Jio 218.8, Vi 180 rupees): Communications Today, December 2026
- TRAI regulation on correcting excess billing (draft, 2023): https://www.trai.gov.in/sites/default/files/Draft_Regulation_24022023_0.pdf

---

<a id="japanese"></a>

# 市場での位置づけと、目標・KPI

いまのやり方と既存の製品に対するこのシステムの位置と、その価値を、減らせる時間 → 日数 → 金額で示す。
ここの数字は、公開の資料と、この提案で置いた仮定から作った。仮定は表に出し、事業者と確かめ直す前提。

## 1. いまのやり方と、既存の製品

| | いまの手作業(課題文) | 既存の収益保証の製品 | このシステム |
|---|---|---|---|
| 主な例 | CDR のファイル、チャージの記録、料金表の PDF、苦情のチケットを、分析担当が手で突き合わせる | Subex(収益保証、LLM の調査 copilot も出している)、Mobileum、Amdocs(請求の説明の GenAI エージェント)など | 届いた記録をその場で検査し、インシデントにまとめ、copilot が根拠つきで説明する |
| 検知 | 気づくまで何日も(課題文: 取り漏れは「何日も」続く) | 決めた検査を回し、アラームと画面を出す | 記録が届くたびに検査する |
| 原因と影響 | 人が別々の画面とファイルを行き来して探す | アラームと画面は出るが、まとめて原因を絞るのは人 | アラームを場所(料金、装置、地域、相手先)でまとめ、原因の候補を順位づけし、影響を受けた加入者と金額を出す |
| 説明 | 窓口の担当が、記録を読んで加入者に説明する | 製品によっては請求の説明の AI がある | 利用・料金・チャージの記録と料金表の条項を引用して説明する。引用の無い主張は捨てる |
| 是正 | 残高の訂正の統制が弱い(課題文) | 是正は課金システムの側で別に行う | 提案 → 役割ごとの上限 → 2人目の承認 → 冪等なバッチで実行 → 突き合わせ。全部を監査の記録に残す |
| 加入者のデータ | 担当者が平文で見る | 製品による | 取り込みの時点でトークンにする。LLM・索引・ログに平文を出さない。外せるのは権限のある人だけで、記録が残る |

既存の製品との違いを一言で言うと: **検知から是正までを1本の流れにし、その全部の段で加入者のデータを平文で外に出さないこと。**
大手の製品は検査の種類が多い。このシステムは既存の 150 種類を順に移す前提(ADR 0008)で、ここは弱点として言う。

## 2. 目標と KPI

### 置いた仮定

| 項目 | 値 | 出どころ |
|---|---|---|
| 加入者 | 5,000 万(プリペイド) | 課題文 |
| 1人あたりの月の収益(ARPU) | 220 ルピー | インドの大手3社の Q2 FY27 の ARPU: Airtel 271、Jio 218.8、Vi 180 ルピー(Communications Today、2026 年 12 月)。Jio の値に近い |
| 年の収益 | 約 1,320 億ルピー(5,000 万 × 220 × 12) | 上から計算 |
| 収益の漏れ | 収益の 1.5〜1.9%(年に約 20〜25 億ルピー) | TM Forum の収益保証の調査(2017/18 は 1.9%、2019/20 は 1.5%)。自己申告の推定 |
| いまの、気づいて止めるまでの時間 | 3 日 | 仮定: 課題文の「何日も」を 3 日と置いた |
| このシステムで、気づいて止めるまでの時間 | 半日 | 目標。検知とインシデントは5分以内(課題文)。料金の巻き戻しの確認と承認に人の時間がかかるので、半日と置いた |
| 分析担当の1件あたりの調査 | いま 2 人日 → 0.5 人日 | 仮定。手で突き合わせる時間の多くを、まとめ・順位づけ・影響の計算が代わる |

### 1件のインシデントで変わる金額(例: 課題文のサンプル問い1)

「4 つのサークルでデータの収益が 9% 減った」場合:

- 1日の収益: 5,000 万 × 220 ÷ 30 ≈ 3.67 億ルピー
- 22 サークルのうち 4 つ: 3.67 億 × 4 ÷ 22 ≈ 1日 約 6,700 万ルピー
- 9% の減りは、1日 **約 600 万ルピー** の取り漏れ(発表の資料の値)
- これは上限: その地域の収益をすべてデータの収益とみなし、収益が 22 サークルに均等に分かれると置いた
- 止めるまでを 3 日 → 半日にすると、2.5 日分 = **1件で約 1,500 万ルピー** を守れる(これも上限)

取りすぎの場合(サンプル問い5: 82,000 人に 50 ルピー)は、返金の 410 万ルピーそのものは変わらない(返すべき額)。
変わるのは、取りすぎが続く日数(1日ごとに対象と返金が増える)と、窓口に来る苦情の数と、規制の対応(TRAI は過大請求の
是正と返金を求めている)。

### KPI(運用で毎日見るもの)

| KPI | いま(仮定) | 目標 | このシステムのどこで測るか |
|---|---|---|---|
| 検知までの時間(影響を受けた最初の記録 → インシデントを開く) | 日単位 | 分単位(値は事業者と決める) | Operations の画面の「Time to detect · p50 / p95」 |
| アラーム → インシデント | 人が手でまとめる | 5 分以内(課題文) | `GET /ops/metrics` の `alarm_to_incident_seconds`(画面には出していない)。VM で中央値 108 秒、P95 211 秒、5 分を超えたのはアラーム 6,006 件中 88 件(1.5%)(`evidence/detection/2026-12-17-vm-alarm-to-incident.md`) |
| 止めるまでの時間(インシデント → 是正の実行) | 3 日 | 半日 | 是正の状態の時刻(提案 → 承認 → 実行) |
| 取り戻した漏れの金額 | 測っていない | 月ごとに報告 | Operations の画面の「Leakage stopped」と「Credits paid」 |
| 分析担当1件あたりの調査の時間 | 2 人日 | 0.5 人日 | 事業者と一緒に測る(このシステムだけでは測れない) |
| 是正の統制 | 弱い | 承認の無い実行 0 件、全件に監査の記録 | 監査の記録 |

### 費用との比べ

- copilot の LLM の費用と、本番の規模の台数: `docs/capacity-cost.md`(請求の問い合わせ 1問 約 $0.001、収益保証の調査 1問 約 $0.026。
  400 人が1日 30 問で、8 割が請求の問い合わせ(仮定)なら1か月 約 $2,200)
- 上の例のインシデント1件で守れる額(約 1,500 万ルピー。上限)は、LLM の年の費用を大きく上回る。ただし、守れる金額は仮定に強く依存する。
  事業者のいまの「止めるまでの時間」と、年のインシデントの件数を確かめて、数字を入れ直す

## 出典

- TM Forum Revenue Assurance Survey Report 2017/18: https://www.tmforum.org/wp-content/uploads/2018/03/TMF_Revenue-Assurance_Survey_201718_v1_1.pdf
- Ericsson(TM Forum 2019/20 の 1.5% を引用): https://www.ericsson.com/en/blog/2020/9/an-ai-use-case-for-reducing-revenue-leakages
- Subex の収益保証(LLM の調査 copilot): https://www.subex.com/revenue-assurance/
- Omdia telecom billing market radar 2025(Amdocs の請求の説明の GenAI エージェント): https://pages.netcracker.com/rs/937-BYM-547/images/omdia_telecom_billing_market_radar_2025_Netcracker.pdf
- インドの ARPU、Q2 FY27(Airtel 271、Jio 218.8、Vi 180 ルピー): Communications Today、2026 年 12 月
- TRAI の過大請求の是正の規則(案、2023): https://www.trai.gov.in/sites/default/files/Draft_Regulation_24022023_0.pdf
