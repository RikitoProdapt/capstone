# Where AI is used, and answers to expected questions

_Japanese version below: [日本語](#japanese)_

Preparation for the presentation and Q&A (plan 21.5, 21.6). Only numbers with records are written, with where the record is. As of 2026-12-16.

## 1. Where AI (LLM) is used and where it is not

| Task | LLM | Reason |
|---|---|---|
| Ingestion, masking, checks (rating cross-check, duplicates, balances, sequence numbers, settlement, etc.) | Not used | Needs 20,000 per second and correctness with no loss and no duplicates. Rules give a clear yes/no. Must keep running when the LLM is down (the brief: charging does not depend on the LLM) |
| Grouping alarms, ranking causes, impact amounts | Not used | The evidence can be counted. The same input giving the same answer is the basis for audit and for remediation amounts. Top-3 cause accuracy is 100% (`evidence/eval/2026-12-15.md`) |
| Explaining bills, answering incident investigation questions | **Used** | Reading records, tariff clauses and incident evidence against the person's question and writing it up is where people spend the most time today (`docs/business-case.md`). Every answer must carry citations, and the system checks that the citations exist |
| Proposing remediation (credits, rollbacks) | Recommendation only | Targets and amounts are computed from the detection results, not by the LLM. The LLM only writes a recommendation; a person submits the proposal from fields on the screen (ADR 0014). Execution happens only after the approval flow (role limits, second person). Instructions planted in complaint text are not followed (`injection.not_followed`) |
| Grading evaluations | Used (grader) | Clarity of an explanation, or whether it got the reason right, is hard to grade with rules. For amounts and similar, the system compares the numbers the grader extracted with the correct answer |

When the LLM is down: detection keeps running, and the copilot returns records-only answers that state "the LLM is unavailable" (`evidence/failures/2026-12-15-outages.md`).

## 2. Expected questions

**When and how does it fail**
- LLM down or slow → degraded mode (records-only answers). Detection is not affected.
- Vector DB down → keeps answering with keyword search, and re-indexes in the background when it is back (recovered in 137 s).
- Kafka down → files in the inbox remain, and after recovery it catches up with no loss and no duplicates (within 3.5 minutes).
- Treating normal rounding differences as anomalies → the settlement check currently has no tolerance, so extra alarms appear (known issue; `docs/release-notes.md`).
- Reference table missing right after a rebuild → ingestion does not start (it does not silently create wrong tokens; found and fixed in a drill).

**If demand reaches this volume**
- 20,000 per second: on the VM (8 cores), the checks handle about 28,000 per second, and store-loader with 4 processes about 45,000 per second (`evidence/load/`). Machine sizing is in
  `docs/scaling.md`.
- 400 concurrent users: one API process runs 32 copilot answers concurrently, 160–180 questions per minute. 400 users need about 13 processes (`docs/capacity-cost.md`).
- Cost: about $0.008 per question (default model). If 400 users ask 30 questions a day, about $2,800 a month (`docs/capacity-cost.md`).

**Where does latency grow**
- In ingestion: the checks (reading and writing per-subscriber state), then store-loader.
- In the copilot: LLM response time (per question P50 10 s, P95 20 s). It does not reach the P95 target of 8 s. The light model gives P95 8.4 s, but
  quality drops (`evidence/copilot/2026-12-16-model-comparison.md`).
- With 50 users asking at once, screen requests waited on the API's thread pool (up to 4.3 s). Giving the copilot its own pool brought it to 0.37 s.

**If you change this**
- Switching models: only the settings `INQUIRY_AGENT_MODEL` (subscriber cases) and `RA_AGENT_MODEL` (incidents). Run the evaluation (`racopilot.evalset`) with the same questions and compare.
- Changing the checks' lateness tolerance (window): the amount of state changes in proportion to the window (ADR 0011).
- Adding or changing tariffs: once the document is ingested, it applies to checks and explanations per version.

**Security**
- Clear data exists only in the clear zone, the vault, and on the screens of authorized people (trust boundaries in `docs/architecture.md`).
- We confirmed, with tests and with sweeps of the running environment, that no clear data reaches the three exits (LLM, embeddings, logs) (0 leaks).
- Authorization negative tests (a partner's staff asking for call history, opening a subscriber in another region, fraud investigation notes, instructions planted in a complaint, a revoked
  role, unmasking without permission) are all refused and recorded in the audit log.

**Trade-offs**
- No LLM in detection → explanations stay within the rules. New kinds of anomalies are reviewed by people in the degree-side table (difference from normal).
- One agent (ADR 0006) → keeps the number of calls and cost down. Coordination among multiple agents is not built.
- Prototype with everything on one machine → redundancy and separation (clear and masked records in Kafka) are the production target (`docs/architecture.md`).

**What is not built** (scope table in `docs/release-notes.md`)
- SMS notifications, coordination among multiple agents, usage fraud patterns (SIM box, etc.), revenue forecasting per region, one end-to-end trace from ingestion to detection,
  scaling to 1.5 billion records a day and 50 ms charging decisions (design only).

---

<a id="japanese"></a>

# AI を使う所と、想定の質問への答え

発表と質疑のための準備(計画 21.5、21.6)。数字は記録のあるものだけを書き、記録の場所を添える。2026-12-16 時点。

## 1. AI(LLM)を使う所と、使わない所

| 仕事 | LLM | 理由 |
|---|---|---|
| 取り込み、マスク、検査(料金の突き合わせ、重複、残高、連番、精算など) | 使わない | 毎秒 2 万件の量と、落ちも二重もない正しさが要る。規則で白黒がつく。LLM が止まっても動き続ける必要がある(課題文: 課金は LLM に依存しない) |
| アラームのまとめ、原因の順位、影響の額 | 使わない | 根拠を数えて出せる。同じ入力から同じ答えが出ることが、監査と是正の額の根拠になる。原因の上位3位は 100%(`evidence/eval/2026-12-15.md`) |
| 請求の説明、インシデントの調査の受け答え | **使う** | 記録・料金表の条項・インシデントの根拠を、その人の問いに合わせて読み解き、文にする所が、いま人が一番時間を使う所(`docs/business-case.md`)。答えには必ず引用を付け、引用が実在するかをシステムが確かめる |
| 是正(補償、巻き戻し)の提案 | 勧めだけ | 対象と額の計算は LLM ではなく検知の結果から出す。LLM は勧めを文で書くだけで、提案は画面の欄から人が出す(ADR 0014)。実行は承認の流れ(役割の上限、2人目)を通ってから。苦情の文に仕込まれた指示には従わない(`injection.not_followed`) |
| 評価の採点 | 使う(採点役) | 説明の分かりやすさや、理由を言い当てたかは、規則で採点しにくい。額などは採点役が読み取った数を、システムが正解と比べる |

LLM が止まったとき: 検知は動き続け、copilot は「LLM が使えない」と示した記録だけの答えを返す(`evidence/failures/2026-12-15-outages.md`)。

## 2. 想定の質問

**いつ、どう失敗するか**
- LLM が止まる・遅い → 縮退モード(記録だけの答え)。検知は影響を受けない。
- ベクトル DB が止まる → 語の検索で答え続け、戻ったら裏で索引を入れ直す(137 秒で戻った)。
- Kafka が止まる → 受け口のファイルは残り、戻ってから落ちも二重もなく追いつく(3 分半以内)。
- 正常な端数を異常と見る → いまは精算の検査に許容幅が無く、余計なアラームが出る(既知の問題。`docs/release-notes.md`)。
- 作り直した直後に参照表が無い → 取り込みは始めない(黙って誤ったトークンを作らない。訓練で見つけて直した)。

**要求がこの量になったら**
- 毎秒 2 万件: VM(8 コア)で検査は毎秒 約 2.8 万件、store-loader は 4 プロセスで毎秒 約 4.5 万件(`evidence/load/`)。台数の目安は
  `docs/scaling.md`。
- 同時に 400 人: API 1 プロセスで copilot を同時に 32 本、1分 160〜180 問。400 人なら 約 13 プロセス(`docs/capacity-cost.md`)。
- 費用: 1問 約 $0.008(既定のモデル)。400 人が1日 30 問なら1か月 約 $2,800(`docs/capacity-cost.md`)。

**どこで遅れが大きくなるか**
- 取り込みでは、検査(加入者ごとの状態の読み書き)、次に store-loader。
- copilot では、LLM の応答の時間(1問 P50 10 秒、P95 20 秒)。目標の P95 8 秒には届かない。軽いモデルなら P95 8.4 秒だが、
  品質が下がる(`evidence/copilot/2026-12-16-model-comparison.md`)。
- 50 人が同時に聞くと、API のスレッドの枠で画面の要求が待った(最大 4.3 秒)。copilot を専用の枠にして 0.37 秒にした。

**ここを変えたら**
- モデルを替える: `INQUIRY_AGENT_MODEL`(加入者の案件)と `RA_AGENT_MODEL`(インシデント)の設定だけ。評価(`racopilot.evalset`)を同じ問いで流して比べる。
- 検査の遅れの許容(窓)を変える: 状態の量が窓に比例して変わる(ADR 0011)。
- 料金表を足す・変える: 文書を取り込めば、版ごとに検査と説明に効く。

**セキュリティ**
- 平文は clear zone と保管庫と、権限のある人の画面の上だけ(`docs/architecture.md` の信頼の境界)。
- 3つの出口(LLM、埋め込み、ログ)に平文が出ないことを、試験と、動いている環境の見回りで確かめた(漏れ 0 件)。
- 権限の否定テスト(相手先の担当が通話履歴を求める、別地域の加入者を開く、不正調査のメモ、苦情に仕込んだ指示、取り消された
  役割、権限なしのマスク解除)は、どれも断られて監査に残る。

**引き換え**
- 検知に LLM を使わない → 説明は規則の範囲。新しい型の異常は、程度側の表(ふだんとの差)で人が見る。
- エージェントは1つ(ADR 0006) → 呼び出しの回数と費用を抑える。複数のエージェントの連携は作っていない。
- 1台に全部を置いた試作 → 冗長化と分離(Kafka の平文と伏せた記録)は本番の目標(`docs/architecture.md`)。

**作っていないもの**(`docs/release-notes.md` の範囲の表)
- SMS の通知、複数のエージェントの連携、利用の不正の型(SIM box など)、地域ごとの収益の予測、取り込みから検知までの1本の追跡、
  1日 15 億件・課金判定 50 ms への拡張(設計だけ)。
