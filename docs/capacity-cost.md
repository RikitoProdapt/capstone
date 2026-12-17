# Capacity, token and cost estimates

_Japanese version below: [日本語](#japanese)_

The machines needed at production scale (the brief: 1.5 billion records a day, about 20,000 per second at peak, 50 million subscribers, 400 concurrent users), and the copilot's LLM cost.
Measured values (with records) are kept apart from assumptions (marked **assumption**). As of 2026-12-16.

## 1. Ingestion to detection

The machine sizing is the "Overall estimate" in `docs/scaling.md` (estimated from measured values). Key points:

- To run 20,000 per second in normal operation: about 8–10 cores (about 13–16 with headroom for catching up), about 32–40GB of memory, and about 1TB of disk for ClickHouse.
- Measured: on the VM (8 cores), the checks handled about 28,000 per second, and store-loader with 4 processes about 45,000 per second (`evidence/load/`).
- The first bottleneck is the checks (reading and writing per-subscriber state), then store-loader.

## 2. Copilot

### Measured values (`evidence/eval/2026-12-15.md`, `evidence/copilot/2026-12-16-model-comparison.md`, `evidence/load/2026-12-16-copilot-50.md`)
| | gpt-6.1-sol (default) | gpt-6-luna |
|---|---|---|
| Input / output tokens per call (average) | 5,736 / 296 | 5,641 / 262 |
| Cost per call (average) | $0.0056 | $0.0004 |
| Calls per answer (average) | 1.37 | 1.74 |
| **Cost per answer** | **About $0.0077** | **About $0.0007** |
| LLM time per answer P50 / P95 | 10.1 / 20.2 s | 2.5 / 8.4 s |

Unit prices are `PRICES` in `services/src/racopilot/copilot/llm.py` (a third-party price compilation; not yet checked against OpenAI's pricing page).

### 400 concurrent users
- One API process produced 32 copilot answers concurrently and returned 160–180 questions per minute (load test with 50 users; 0 errors).
- For 400 users asking at once, about **13 API processes** (32 × 13). Each process uses little CPU and memory (most of the answer time is waiting
  for the LLM), so the number of processes, not machines, is what matters.
- The LLM side's limits (requests and tokens per minute) were not hit in the test. If 400 users ask non-stop (the next question every 10 s after an answer),
  sol would need about 3,300 calls and about 20 million tokens per minute (400 users × 6 questions × 1.37 calls × 6,030 tokens). Real usage
  is far lower, but **confirm the contract limits before production**.

### Daily cost (**assumption**: 400 RA analysts and contact centre agents, 30 questions per person per day)
| | gpt-6.1-sol | gpt-6-luna |
|---|---|---|
| Answers per day | 12,000 questions | 12,000 questions |
| Tokens per day | About 100 million (12,000 × 1.37 × 6,030) | About 130 million (12,000 × 1.74 × 5,900) |
| Cost per day | About $92 | About $8 |
| Per month (30 days) | About $2,800 | About $250 |

- The grader (evaluation) costs extra. One AI-quality gate run at release costs about $2–4 (31 evaluation questions plus grading).
- Ways to lower cost: use the light model for questions with short answers and the heavy model for questions that need investigation. Shorten the results of the initial tools (most of the input
  is tool results).

---

<a id="japanese"></a>

# キャパシティと、トークン・費用の見積もり

本番の規模(課題文: 1日 15 億件・山で毎秒 約2万件、5,000 万加入者、同時に 400 人)に要る台数と、copilot の LLM の費用。
測った値(記録のあるもの)と、置いた仮定(**仮定**と書く)を分ける。2026-12-16 時点。

## 1. 取り込みから検知まで

台数の目安は `docs/scaling.md` の「全体の目安」(測った値からの推定)。要点:

- 毎秒 2 万件をふだん流すのに、コアで 約 8〜10(取り戻しの余裕込みで 約 13〜16)、メモリ 約 32〜40GB、ディスクは ClickHouse に 約 1TB。
- 測った値: VM(8 コア)で、検査は毎秒 約 2.8 万件、store-loader は 4 プロセスで毎秒 約 4.5 万件(`evidence/load/`)。
- 最初に詰まるのは検査(加入者ごとの状態の読み書き)、次に store-loader。

## 2. copilot

### 測った値(`evidence/eval/2026-12-15.md`、`evidence/copilot/2026-12-16-model-comparison.md`、`evidence/load/2026-12-16-copilot-50.md`)
| | gpt-6.1-sol(既定) | gpt-6-luna |
|---|---|---|
| 1回の呼び出しの入力 / 出力トークン(平均) | 5,736 / 296 | 5,641 / 262 |
| 1回の呼び出しの費用(平均) | $0.0056 | $0.0004 |
| 1問の答えの呼び出しの回数(平均) | 1.37 | 1.74 |
| **1問の答えの費用** | **約 $0.0077** | **約 $0.0007** |
| 1問の答えの LLM の時間 P50 / P95 | 10.1 / 20.2 秒 | 2.5 / 8.4 秒 |

単価は `services/src/racopilot/copilot/llm.py` の `PRICES`(第三者の価格の集計。OpenAI の価格のページとの照合はまだ)。

### 同時に 400 人
- API 1 プロセスで copilot の答えを同時に 32 本作り、1分あたり 160〜180 問を返した(50 人の負荷試験。エラー 0)。
- 400 人が同時に聞くなら、API を **約 13 プロセス**(32 本 × 13)。1 プロセスの CPU とメモリは小さい(答えの時間のほとんどは LLM を
  待っている)ので、台数ではなくプロセスの数で足りる。
- LLM の側の上限(1分あたりの要求とトークン)は試験で当たっていない。400 人が休みなく聞き続けると(答え 10 秒ごとに次の問い)、
  sol で1分あたり 約 3,300 回の呼び出しと 約 2,000 万トークン(400 人 × 6 問 × 1.37 回 × 6,030 トークン)。実際の使い方では
  これよりずっと少ないが、**契約の上限を本番の前に確かめる**。

### 1日の費用(**仮定**: 分析担当と窓口 400 人が、1人 1日 30 問)
| | gpt-6.1-sol | gpt-6-luna |
|---|---|---|
| 1日の答え | 12,000 問 | 12,000 問 |
| 1日のトークン | 約 1 億(12,000 × 1.37 × 6,030) | 約 1.3 億(12,000 × 1.74 × 5,900) |
| 1日の費用 | 約 $92 | 約 $8 |
| 1か月(30 日) | 約 $2,800 | 約 $250 |

- 採点役(評価)は別にかかる。release の関門の AI 品質1回で 約 $2〜4(評価の問い 31 問と採点)。
- 費用を下げる手: 答えの短い問いは軽いモデル、調べる問いは重いモデルと使い分ける。開始のツールの結果を短くする(入力の
  ほとんどはツールの結果)。
