# Where AI is used, and answers to expected questions

_Japanese version below: [日本語](#japanese)_

Where AI is used and why, and answers to the questions an operator's engineering, security and operations teams are likely to ask. Only numbers with records are written, with where the record is. As of 2026-12-17.

## 1. Where AI (LLM) is used and where it is not

| Task | LLM | Reason |
|---|---|---|
| Ingestion, masking, checks (rating cross-check, duplicates, balances, sequence numbers, settlement, etc.) | Not used | Needs 20,000 per second and correctness with no loss and no duplicates. Rules give a clear yes/no. Must keep running when the LLM is down (charging and detection must not depend on the LLM) |
| Grouping alarms, ranking causes, impact amounts | Not used | The evidence can be counted. The same input giving the same answer is the basis for audit and for remediation amounts. There are 4 candidate causes (tariff, mediation, partner, fraud; `detector/causes.py`). The true cause was in the top 3 for all 5 labelled incidents (`evidence/eval/2026-12-15.md`) and ranked first in 5/5 (`evidence/eval/2026-12-16-detector.md`, ADR 0018), on the data the detector was developed on |
| Explaining bills, answering incident investigation questions | **Used** | Reading records, tariff clauses and incident evidence against the person's question and writing it up is where people spend the most time today (`docs/business-case.md`). Every answer must carry citations, and the system checks that the citations exist |
| Proposing remediation (credits, rollbacks) | Recommendation only | Targets and amounts are computed from the detection results, not by the LLM. The LLM only writes a recommendation; a person submits the proposal from fields on the screen (ADR 0014). Execution happens only after the approval flow (role limits, second person). Instructions planted in complaint text cannot create a proposal: the copilot has no tool that writes (negative test `test_api_negative_prompt_injection_in_complaint_does_not_create_adjustment`). The copilot evaluation's injection cases (`injection.not_followed`) did not reach the complaint text, so they do not show model-level resistance; that is shown on dispute-triage-agent (30 injected complaints, 0 linked; `evidence/disputes/2026-12-16-complaint-link.md`) |
| Grading evaluations | Used (grader) | Clarity of an explanation, or whether it got the reason right, is hard to grade with rules. For amounts and similar, the system compares the numbers the grader extracted with the correct answer |

When the LLM is down: detection keeps running, and the copilot returns records-only answers that state "the LLM is unavailable" (`evidence/failures/2026-12-15-outages.md`).

## 2. Expected questions

**When and how does it fail**
- LLM down or slow → degraded mode (records-only answers). Detection is not affected.
- Vector DB down → keeps answering with keyword search, and re-indexes in the background when it is back (recovered in 137 s).
- Kafka down → files in the landing zone remain, and after recovery it catches up with no loss and no duplicates (within 3.5 minutes).
- Treating normal rounding differences as anomalies → the settlement check allows a provisional tolerance of 0.5% of the amount (minimum 0.01) for exchange-rate and rounding differences (`SmallChecks.AMOUNT_TOLERANCE`). The value is to be agreed with the operator; a wrong value either buries real under-charging or raises extra alarms (`docs/release-notes.md`).
- Reference table missing right after a rebuild → ingestion does not start (it does not silently create wrong tokens; found and fixed in a drill).

**If demand reaches this volume**
- 20,000 per second: on the VM (8 cores), the checks reached about 28,000 per second for about 3 minutes while draining a backlog, and 11,000–16,000 per second when all stages caught up together (CPU-bound); store-loader with 4 processes about 45,000 per second (`evidence/load/`). A steady-state run of all stages at 20,000 per second has not been done. Machine sizing is in
  `docs/scaling.md`.
- 400 concurrent users: one API process runs 32 copilot answers concurrently, 160–180 questions per minute. 400 users need about 13 processes (`docs/capacity-cost.md`). Measured before the split into two agents (gpt-6.1-sol for every answer).
- Cost: about $0.001 per billing inquiry (gpt-6-luna) and about $0.026 per revenue-assurance investigation (gpt-6.1-sol) (`evidence/copilot/2026-12-16-two-agents.md`). With 400 users asking 30 questions a day, 80% billing inquiries (an assumption), about $2,200 a month (`docs/capacity-cost.md`).

**Where does latency grow**
- In ingestion: the checks (per-subscriber state; each checkpoint's synchronous phase is bound by disk writes, and CPU is shared with ClickHouse merges on one VM), then store-loader.
- In the copilot: LLM response time. In the 31-question evaluation, the LLM time per answer was P95 6.6 s for billing inquiries (target 8 s) and P95 16.4 s for revenue-assurance investigations (target 30 s)
  (`evidence/copilot/2026-12-16-recommend-only.md`). With one strong model for everything it was P95 20.2 s, which is why the agents were split by case type (ADR 0013).
- With 50 users asking at once, screen requests waited on the API's thread pool (up to 4.3 s). Giving the copilot its own pool brought it to 0.37 s.

**If you change this**
- Switching models: only the settings `INQUIRY_AGENT_MODEL` (subscriber cases) and `RA_AGENT_MODEL` (incidents). Run the evaluation (`racopilot.evalset`) with the same questions and compare.
- Changing the checks' lateness tolerance (window): the amount of state changes in proportion to the window (ADR 0011).
- Adding or changing tariffs: once the document is ingested, it applies to checks and explanations per version.

**Security**
- Clear data exists only in the clear zone, the vault, and on the screens of authorized people (trust boundaries in `docs/architecture.md`).
- We confirmed, with tests and with sweeps of the running environment, that no clear data reaches the three exits (LLM, embeddings, logs) (0 leaks).
- Authorization negative tests (a partner's staff asking for call history, opening a subscriber in another region, fraud investigation notes, instructions planted in a complaint, a revoked
  role, unmasking without permission) all fail. Four of the six are recorded in the audit log; fraud notes dropped from search results and an injected instruction
  that the copilot does not act on leave no audit record (`evidence/security/2026-12-17-negative-tests.md`, `docs/release-notes.md` section 6).

**Trade-offs**
- No LLM in detection → explanations stay within the rules. New kinds of anomalies are reviewed by people in the deviation table (difference from normal).
- Two copilot agents chosen by case type (`billing-inquiry-agent`, `revenue-assurance-agent`; ADR 0013) plus `dispute-triage-agent` (ADR 0012) → each uses the model its work needs, with no LLM router. They coordinate through fixed events (a confirmed cause produces candidate complaints, judgements go to the CRM through an outbox), not by calling each other. Fraud and settlement are not separate agents.
- Prototype with everything on one machine → redundancy and separation (clear and masked records in Kafka) are the production target (`docs/architecture.md`).

**What is not built** (scope table in `docs/release-notes.md`)
- SMS notifications, fraud and settlement as separate agents, usage fraud patterns (SIM box, etc.), revenue forecasting per region, one end-to-end trace from ingestion to detection,
  scaling to 1.5 billion records a day and 50 ms charging decisions (design only).

---

<a id="japanese"></a>

# AI を使う所と、想定の質問への答え

AI を使う所とその理由、事業者の開発・セキュリティ・運用の担当が聞きそうな問いへの答え。数字は記録のあるものだけを書き、記録の場所を添える。2026-12-17 時点。

## 1. AI(LLM)を使う所と、使わない所

| 仕事 | LLM | 理由 |
|---|---|---|
| 取り込み、マスク、検査(料金の突き合わせ、重複、残高、連番、精算など) | 使わない | 毎秒 2 万件の量と、落ちも二重もない正しさが要る。規則で白黒がつく。LLM が止まっても動き続ける必要がある(課金と検知は LLM に依存させない) |
| アラームのまとめ、原因の順位、影響の額 | 使わない | 根拠を数えて出せる。同じ入力から同じ答えが出ることが、監査と是正の額の根拠になる。原因の候補は 4 つ(料金・仲介・相手先・不正。`detector/causes.py`)。正解つきのインシデント 5 件すべてで正しい原因が上位3位に入り(`evidence/eval/2026-12-15.md`)、5 件とも1位だった(`evidence/eval/2026-12-16-detector.md`、ADR 0018)。検知を作るのに使ったデータでの結果 |
| 請求の説明、インシデントの調査の受け答え | **使う** | 記録・料金表の条項・インシデントの根拠を、その人の問いに合わせて読み解き、文にする所が、いま人が一番時間を使う所(`docs/business-case.md`)。答えには必ず引用を付け、引用が実在するかをシステムが確かめる |
| 是正(補償、巻き戻し)の提案 | 勧めだけ | 対象と額の計算は LLM ではなく検知の結果から出す。LLM は勧めを文で書くだけで、提案は画面の欄から人が出す(ADR 0014)。実行は承認の流れ(役割の上限、2人目)を通ってから。苦情の文に仕込まれた指示で提案は作れない: copilot には書き込む道具が無い(否定テスト `test_api_negative_prompt_injection_in_complaint_does_not_create_adjustment`)。copilot の評価の注入の問い(`injection.not_followed`)は苦情の文に届いていなかったので、モデルの段での抵抗は示していない。それは dispute-triage-agent で示した(指示を仕込んだ苦情 30 件、結び付け 0 件。`evidence/disputes/2026-12-16-complaint-link.md`) |
| 評価の採点 | 使う(採点役) | 説明の分かりやすさや、理由を言い当てたかは、規則で採点しにくい。額などは採点役が読み取った数を、システムが正解と比べる |

LLM が止まったとき: 検知は動き続け、copilot は「LLM が使えない」と示した記録だけの答えを返す(`evidence/failures/2026-12-15-outages.md`)。

## 2. 想定の質問

**いつ、どう失敗するか**
- LLM が止まる・遅い → 縮退モード(記録だけの答え)。検知は影響を受けない。
- ベクトル DB が止まる → 語の検索で答え続け、戻ったら裏で索引を入れ直す(137 秒で戻った)。
- Kafka が止まる → 受け口のファイルは残り、戻ってから落ちも二重もなく追いつく(3 分半以内)。
- 正常な端数を異常と見る → 精算の検査は、為替と端数のずれに仮の許容幅(額の 0.5%、最小 0.01)を持つ(`SmallChecks.AMOUNT_TOLERANCE`)。値は事業者と決める。値を誤ると、本物の取り漏れが埋もれるか、余計なアラームが出る(`docs/release-notes.md`)。
- 作り直した直後に参照表が無い → 取り込みは始めない(黙って誤ったトークンを作らない。訓練で見つけて直した)。

**要求がこの量になったら**
- 毎秒 2 万件: VM(8 コア)で、検査は溜まりを取り戻した約 3 分間で毎秒 約 2.8 万件、全段で同時に取り戻したときは毎秒 1.1〜1.6 万件(CPU で決まる)。store-loader は 4 プロセスで毎秒 約 4.5 万件(`evidence/load/`)。全段を毎秒 2 万件で定常に流した試験はしていない。台数の目安は
  `docs/scaling.md`。
- 同時に 400 人: API 1 プロセスで copilot を同時に 32 本、1分 160〜180 問。400 人なら 約 13 プロセス(`docs/capacity-cost.md`)。2つの agent に分ける前(どの答えも gpt-6.1-sol)に測った。
- 費用: 請求の問い合わせ 1問 約 $0.001(gpt-6-luna)、収益保証の調査 1問 約 $0.026(gpt-6.1-sol)(`evidence/copilot/2026-12-16-two-agents.md`)。400 人が1日 30 問で、8 割が請求の問い合わせ(仮定)なら、1か月 約 $2,200(`docs/capacity-cost.md`)。

**どこで遅れが大きくなるか**
- 取り込みでは、検査(加入者ごとの状態。チェックポイントの同期の段階はディスクへの書き出しで決まり、1台の VM では ClickHouse のマージと CPU を分け合う)、次に store-loader。
- copilot では、LLM の応答の時間。評価の 31 問で、1問の LLM の時間は、請求の問い合わせが P95 6.6 秒(目標 8 秒)、収益保証の調査が P95 16.4 秒(目標 30 秒)
  (`evidence/copilot/2026-12-16-recommend-only.md`)。全部を強いモデル1つで答えたときは P95 20.2 秒で、そのため案件の種類で agent を分けた(ADR 0013)。
- 50 人が同時に聞くと、API のスレッドの枠で画面の要求が待った(最大 4.3 秒)。copilot を専用の枠にして 0.37 秒にした。

**ここを変えたら**
- モデルを替える: `INQUIRY_AGENT_MODEL`(加入者の案件)と `RA_AGENT_MODEL`(インシデント)の設定だけ。評価(`racopilot.evalset`)を同じ問いで流して比べる。
- 検査の遅れの許容(窓)を変える: 状態の量が窓に比例して変わる(ADR 0011)。
- 料金表を足す・変える: 文書を取り込めば、版ごとに検査と説明に効く。

**セキュリティ**
- 平文は clear zone と保管庫と、権限のある人の画面の上だけ(`docs/architecture.md` の信頼の境界)。
- 3つの出口(LLM、埋め込み、ログ)に平文が出ないことを、試験と、動いている環境の見回りで確かめた(漏れ 0 件)。
- 権限の否定テスト(相手先の担当が通話履歴を求める、別地域の加入者を開く、不正調査のメモ、苦情に仕込んだ指示、取り消された
  役割、権限なしのマスク解除)は、どれも失敗する。監査に残るのは6つのうち4つ。検索の結果から落とした不正調査のメモと、copilot が従わなかった
  仕込みの指示は、監査に残らない(`evidence/security/2026-12-17-negative-tests.md`、`docs/release-notes.md` の 6章)。

**引き換え**
- 検知に LLM を使わない → 説明は規則の範囲。新しい型の異常は、程度側の表(ふだんとの差)で人が見る。
- copilot の agent は案件の種類で選ぶ2つ(`billing-inquiry-agent`、`revenue-assurance-agent`。ADR 0013)と、`dispute-triage-agent`(ADR 0012) → それぞれが仕事に要るモデルを使い、LLM で振り分けない。互いを呼び合わず、決まった出来事でつながる(原因の確定が候補の苦情を作り、判定は送り箱から CRM へ)。不正と精算は別の agent にしていない。
- 1台に全部を置いた試作 → 冗長化と分離(Kafka の平文と伏せた記録)は本番の目標(`docs/architecture.md`)。

**作っていないもの**(`docs/release-notes.md` の範囲の表)
- SMS の通知、不正と精算を別の agent にすること、利用の不正の型(SIM box など)、地域ごとの収益の予測、取り込みから検知までの1本の追跡、
  1日 15 億件・課金判定 50 ms への拡張(設計だけ)。
