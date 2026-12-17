# Capacity, token and cost estimates

_Japanese version below: [日本語](#japanese)_

The machines needed at production scale (the brief: 1.5 billion records a day, about 20,000 per second at peak, 50 million subscribers, 400 concurrent users), and the copilot's LLM cost.
Measured values (with records) are kept apart from assumptions (marked **assumption**). As of 2026-12-16.

## 1. Ingestion to detection

The machine sizing is the "Overall estimate" in `docs/scaling.md` (estimated from measured values). Key points:

- To run 20,000 per second in normal operation: about 8–10 cores (about 13–16 with headroom for catching up), about 32–40GB of memory, and about 1TB of disk for ClickHouse. These are estimates; a steady-state run of all stages together at 20,000 per second has not been done.
- Measured on the VM (8 cores): the checks handled about 28,000 per second for about 3 minutes while draining a backlog, before state had plateaued (window 6 hours; `evidence/load/2026-12-15-checks-vm-20k.md`). With all stages catching up together and a 1-hour window, the checks ran at 11,000–16,000 per second, because they got only about 2 cores (`evidence/load/2026-12-16-night-20k.md`). store-loader with 4 processes handled about 45,000 per second (`evidence/load/2026-12-15-store-loader-20k.md`).
- The first bottleneck is the checks. What limits them is the synchronous phase of each checkpoint, which is bound by disk writes (2.2 s each time on a quiet disk, 8–13 s when the disk was shared with a large PostgreSQL load; `evidence/load/2026-12-16-checks-rocksdb.md`), and CPU contention with ClickHouse merges when all stages share one VM. store-loader was the next bottleneck with one process and was resolved by running 4.

## 2. Copilot

### Current configuration (ADR 0013, `services/src/racopilot/copilot/agents.py`)

| Agent | Model | Used for |
|---|---|---|
| `billing-inquiry-agent` | gpt-6-luna (`INQUIRY_AGENT_MODEL`); re-answers with gpt-6.1-sol if the citation check fails | Subscriber cases (bill explanations, inquiries) |
| `revenue-assurance-agent` | gpt-6.1-sol (`RA_AGENT_MODEL`) | Incident investigations (cause, impact, actions) |
| `dispute-triage-agent` | gpt-6-luna (same setting as the billing inquiries) | Judging whether candidate complaints belong to a confirmed cause |

### Measured values

Per answer, with the two agents (`evidence/copilot/2026-12-16-two-agents.md`, 31-question evaluation run twice, local stack):

| Route | Answers | LLM time P50 / P95 | Cost per answer |
|---|---|---|---|
| Billing inquiry (luna) | 24 | 5.2 / 10.2 s | About $0.001 (an answer re-done with sol: about $0.023; 1 of 24) |
| Revenue assurance (sol) | 38 | 14.7 / 18.5 s | About $0.026 |

After cutting the round trips for billing inquiries (`evidence/copilot/2026-12-16-recommend-only.md`, run 3): billing inquiry P50 / P95 3.9 / 6.6 s with 1–2 calls per answer (2–3 before), revenue assurance P95 16.4 s. The cost per answer was not broken down per route in that run (answering side $0.58 for 51 calls in total), so the per-answer costs above are from before that change; the billing figure is expected to be the same or lower.

Dispute triage (`evidence/disputes/2026-12-16-complaint-link.md`): 403 candidate complaints for 9 incidents were judged in 24 luna calls (79 s). The token cost of that run was not recorded.

Single-model comparison (before the split; `evidence/copilot/2026-12-16-model-comparison.md`, `evidence/eval/2026-12-15.md`):

| | gpt-6.1-sol | gpt-6-luna |
|---|---|---|
| Input / output tokens per call (average) | 5,736 / 296 | 5,641 / 262 |
| Cost per call (average) | $0.0056 | $0.0004 |
| Calls per answer (average) | 1.37 | 1.74 |

Unit prices are `PRICES` in `services/src/racopilot/copilot/llm.py` (a third-party price compilation; not yet checked against OpenAI's pricing page).

### 400 concurrent users
The load test with 50 concurrent users and the process estimate below were measured **before the split into two agents, with gpt-6.1-sol for every answer** (`evidence/load/2026-12-16-copilot-50.md`). They have not been re-measured with the current configuration.
- One API process produced 32 copilot answers concurrently and returned 160–180 questions per minute (load test with 50 users; 0 errors).
- For 400 users asking at once, about **13 API processes** (32 × 13). Each process uses little CPU and memory (most of the answer time is waiting
  for the LLM), so the number of processes, not machines, is what matters. Billing inquiries now finish faster, so this is expected to be on the safe side for that route.
- The LLM side's limits (requests and tokens per minute) were not hit in the test. If 400 users ask non-stop (the next question every 10 s after an answer),
  sol-only would need about 3,300 calls and about 20 million tokens per minute (400 users × 6 questions × 1.37 calls × 6,030 tokens). Real usage
  is far lower, but **confirm the contract limits before production**.

### Monthly cost (**assumption**)

**Assumptions**: 400 RA analysts and contact centre agents, 30 questions per person per day = 12,000 answers per day; of these, 80% are billing inquiries (contact centre) and 20% are revenue-assurance investigations; 30 days per month. Per-answer costs are the measured two-agent values above.

| | Answers per day | Cost per answer | Per day | Per month |
|---|---|---|---|---|
| Billing inquiries | 9,600 | About $0.001 | About $10 | About $290 |
| Revenue assurance | 2,400 | About $0.026 | About $62 | About $1,870 |
| **Total** | 12,000 | | **About $72** | **About $2,160** |

- The mix drives the cost: revenue-assurance answers cost about 26 times as much as billing inquiries. If every answer were a revenue-assurance investigation, it would be about $9,400 per month; if every answer were a billing inquiry, about $360 per month.
- Re-answers with the stronger model add about $0.022 each; at the measured rate (1 in 24) this adds about $9 per day on 9,600 billing inquiries.
- Dispute triage is not included: its cost depends on the number of candidate complaints per day, and the token cost was not recorded (24 calls for 403 candidates in the measurement).
- The grader (evaluation) costs extra. One AI-quality gate run at release costs about $2–4 (31 evaluation questions plus grading).
- Ways to lower cost further: shorten the results of the initial tools in revenue-assurance investigations (most of the input is tool results).

---

<a id="japanese"></a>

# キャパシティと、トークン・費用の見積もり

本番の規模(課題文: 1日 15 億件・山で毎秒 約2万件、5,000 万加入者、同時に 400 人)に要る台数と、copilot の LLM の費用。
測った値(記録のあるもの)と、置いた仮定(**仮定**と書く)を分ける。2026-12-16 時点。

## 1. 取り込みから検知まで

台数の目安は `docs/scaling.md` の「全体の目安」(測った値からの推定)。要点:

- 毎秒 2 万件をふだん流すのに、コアで 約 8〜10(取り戻しの余裕込みで 約 13〜16)、メモリ 約 32〜40GB、ディスクは ClickHouse に 約 1TB。どれも推定で、全段を一緒に毎秒 2 万件で定常に流した試験はしていない。
- VM(8 コア)で測った値: 検査は、状態が頭打ちになる前に溜まりを取り戻した約 3 分間で毎秒 約 2.8 万件(window 6 時間。`evidence/load/2026-12-15-checks-vm-20k.md`)。全段で同時に取り戻し、window 1 時間のときは、検査は約 2 コアしか得られず毎秒 1.1〜1.6 万件(`evidence/load/2026-12-16-night-20k.md`)。store-loader は 4 プロセスで毎秒 約 4.5 万件(`evidence/load/2026-12-15-store-loader-20k.md`)。
- 最初に詰まるのは検査。速さを決めているのは、チェックポイントごとの同期の段階(ディスクへの書き出しで決まる。静かなディスクで 1 回 2.2 秒、PostgreSQL の大きな取り込みとディスクを分け合うと 8〜13 秒。`evidence/load/2026-12-16-checks-rocksdb.md`)と、全段が 1 台の VM にいるときの ClickHouse のマージとの CPU の取り合い。store-loader は 1 プロセスでは次に詰まり、4 プロセスにして解いた。

## 2. copilot

### いまの構成(ADR 0013、`services/src/racopilot/copilot/agents.py`)

| agent | モデル | 使うところ |
|---|---|---|
| `billing-inquiry-agent` | gpt-6-luna(`INQUIRY_AGENT_MODEL`)。引用の確かめに落ちたら gpt-6.1-sol で答え直す | 加入者の案件(請求の説明、問い合わせ) |
| `revenue-assurance-agent` | gpt-6.1-sol(`RA_AGENT_MODEL`) | インシデントの調査(原因・影響・打ち手) |
| `dispute-triage-agent` | gpt-6-luna(請求の問い合わせと同じ設定) | 候補の苦情が確定した原因のものかの判定 |

### 測った値

2つの agent での1問の答えごと(`evidence/copilot/2026-12-16-two-agents.md`。評価の 31 問を2回、手元の一式):

| 道 | 答え | LLM の時間 P50 / P95 | 1問の答えの費用 |
|---|---|---|---|
| 請求の問い合わせ(luna) | 24 | 5.2 / 10.2 秒 | 約 $0.001(sol で答え直した答えは 約 $0.023。24 問中 1 問) |
| 収益保証(sol) | 38 | 14.7 / 18.5 秒 | 約 $0.026 |

請求の問い合わせの往復を減らした後(`evidence/copilot/2026-12-16-recommend-only.md` の 3 回目): 請求の問い合わせは P50 / P95 が 3.9 / 6.6 秒で、1問あたり 1〜2 回の呼び出し(前は 2〜3 回)、収益保証は P95 16.4 秒。この回は費用を道ごとに分けていない(答える側の合計 $0.58、51 回の呼び出し)ので、上の1問の費用は変更の前の値。請求の側は同じか下がる見込み。

苦情の判定(`evidence/disputes/2026-12-16-complaint-link.md`): インシデント 9 件の候補の苦情 403 件を、luna の 24 回の呼び出し(79 秒)で判定した。この回のトークンの費用は記録していない。

1つのモデルでの比べ(分ける前。`evidence/copilot/2026-12-16-model-comparison.md`、`evidence/eval/2026-12-15.md`):

| | gpt-6.1-sol | gpt-6-luna |
|---|---|---|
| 1回の呼び出しの入力 / 出力トークン(平均) | 5,736 / 296 | 5,641 / 262 |
| 1回の呼び出しの費用(平均) | $0.0056 | $0.0004 |
| 1問の答えの呼び出しの回数(平均) | 1.37 | 1.74 |

単価は `services/src/racopilot/copilot/llm.py` の `PRICES`(第三者の価格の集計。OpenAI の価格のページとの照合はまだ)。

### 同時に 400 人
50 人の負荷試験と下のプロセスの数の見積もりは、**2つの agent に分ける前で、どの答えも gpt-6.1-sol のとき**に測った(`evidence/load/2026-12-16-copilot-50.md`)。いまの構成では測り直していない。
- API 1 プロセスで copilot の答えを同時に 32 本作り、1分あたり 160〜180 問を返した(50 人の負荷試験。エラー 0)。
- 400 人が同時に聞くなら、API を **約 13 プロセス**(32 本 × 13)。1 プロセスの CPU とメモリは小さい(答えの時間のほとんどは LLM を
  待っている)ので、台数ではなくプロセスの数で足りる。請求の問い合わせはいまの方が速く終わるので、その道ではこの見積もりは安全側の見込み。
- LLM の側の上限(1分あたりの要求とトークン)は試験で当たっていない。400 人が休みなく聞き続けると(答え 10 秒ごとに次の問い)、
  sol だけなら1分あたり 約 3,300 回の呼び出しと 約 2,000 万トークン(400 人 × 6 問 × 1.37 回 × 6,030 トークン)。実際の使い方では
  これよりずっと少ないが、**契約の上限を本番の前に確かめる**。

### 1か月の費用(**仮定**)

**仮定**: 分析担当と窓口 400 人が、1人 1日 30 問で、1日 12,000 問。うち 8 割が請求の問い合わせ(窓口)、2 割が収益保証の調査。1か月 30 日。1問の費用は上の2つの agent での実測。

| | 1日の答え | 1問の費用 | 1日 | 1か月 |
|---|---|---|---|---|
| 請求の問い合わせ | 9,600 | 約 $0.001 | 約 $10 | 約 $290 |
| 収益保証 | 2,400 | 約 $0.026 | 約 $62 | 約 $1,870 |
| **合計** | 12,000 | | **約 $72** | **約 $2,160** |

- 費用は割合で決まる。収益保証の答えは請求の問い合わせの約 26 倍。全部が収益保証の調査なら1か月 約 $9,400、全部が請求の問い合わせなら 約 $360。
- 強いモデルでの答え直しは 1 回 約 $0.022 増える。測った割合(24 問に 1 問)なら、請求の問い合わせ 9,600 問で1日 約 $9 増える。
- 苦情の判定は入れていない。1日の候補の苦情の数で決まり、トークンの費用を記録していない(測った回は、候補 403 件に 24 回の呼び出し)。
- 採点役(評価)は別にかかる。release の関門の AI 品質1回で 約 $2〜4(評価の問い 31 問と採点)。
- さらに費用を下げる手: 収益保証の調査で、開始のツールの結果を短くする(入力のほとんどはツールの結果)。
