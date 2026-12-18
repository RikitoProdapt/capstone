# Capacity, token and cost estimates

_Japanese version below: [日本語](#japanese)_

Machines for the brief's scale (1.5 billion records a day, ~20,000/s peak, 50 million subscribers, 400 concurrent users) and the copilot's LLM cost. **Assumption** marks values not measured. As of 2026-12-16.

## 1. Ingestion to detection

About **8–10 cores, 32–40 GB memory and ~1 TB of ClickHouse disk** for 20,000/s (13–16 cores with 2× catch-up headroom). These are estimates from per-component measurements; all stages together at 20,000/s steadily has not been run. Measurements, bottleneck and per-component sizing: `docs/scaling.md`.

## 2. Copilot

### Per answer, by agent

| Agent | Model | Tokens per call (in / out) | Calls per answer | Cost per answer | LLM time P50 / P95 |
|---|---|---|---|---|---|
| `billing-inquiry-agent` | gpt-6-luna; gpt-6.1-sol on citation failure | 5,641 / 262 | 1.74 | ~$0.001 (a sol re-answer ~$0.023; 1 in 24) | 5.2 / 10.2 s |
| `revenue-assurance-agent` | gpt-6.1-sol | 5,736 / 296 | 1.37 | ~$0.026 | 14.7 / 18.5 s |
| `dispute-triage-agent` | gpt-6-luna | Not recorded | 24 calls for 403 candidates (79 s) | Not recorded | — |

Sources: cost and time from the two-agent run (`evidence/copilot/2026-12-16-two-agents.md`, 31 questions × 2); tokens and calls per call from single-model runs before the split (`evidence/copilot/2026-12-16-model-comparison.md`, `evidence/eval/2026-12-15.md`), so they do not multiply out to the cost column; triage from `evidence/disputes/2026-12-16-complaint-link.md`. Unit prices: `PRICES` in `services/src/racopilot/copilot/llm.py`. After cutting round trips (`evidence/copilot/2026-12-16-recommend-only.md`, run 3), billing inquiries take 1–2 calls and 3.9 / 6.6 s; their cost was not re-split and is expected to be the same or lower.

### 400 concurrent users

One API process served 32 answers at once, 160–180 per minute, 0 errors, so 400 users need about **13 API processes** (`evidence/load/2026-12-16-copilot-50.md`). Answer time is mostly waiting for the LLM, so processes, not machines, are the limit.

### Monthly cost (assumption)

**Assumption:** 400 users × 30 questions a day = 12,000 answers; 80% billing inquiries, 20% revenue-assurance investigations; 30 days.

| | Answers per day | Cost per answer | Per day | Per month |
|---|---|---|---|---|
| Billing inquiries | 9,600 | ~$0.001 | ~$10 | ~$290 |
| Revenue assurance | 2,400 | ~$0.026 | ~$62 | ~$1,870 |
| **Total** | 12,000 | | **~$72** | **~$2,160** |

### Caveats

- The mix drives cost: all revenue assurance ~$9,400/month; all billing ~$360/month.
- Sol re-answers add ~$9/day at the measured rate.
- Dispute triage is excluded (token cost not recorded).
- Evaluation adds ~$2–4 per release gate run.
- No 400-user test was run: 400 users is an estimate from the 50-user test, which ran before the agent split with sol for every answer; not re-measured.
- LLM rate limits were not hit; non-stop use with sol only could reach ~3,300 calls and ~20 million tokens per minute; confirm contract limits before production.
- Unit prices come from a third-party compilation, not yet checked against OpenAI's pricing page.

---

<a id="japanese"></a>

# キャパシティと、トークン・費用の見積もり

課題文の規模(1日 15 億件、山で毎秒 約 2 万件、5,000 万加入者、同時に 400 人)に要る機械と、copilot の LLM の費用。**仮定** は測っていない値。2026-12-16 時点。

## 1. 取り込みから検知まで

毎秒 2 万件に、**約 8〜10 コア、メモリ 32〜40GB、ClickHouse のディスク 約 1TB**(2 倍の取り戻しの余裕込みで 13〜16 コア)。コンポーネントごとの実測からの推定で、全段を一緒に毎秒 2 万件で定常に流す試験はしていない。実測、詰まる所、コンポーネントごとの見積もりは `docs/scaling.md`。

## 2. copilot

### agent ごとの1問の答え

| agent | モデル | 1回の呼び出しのトークン(入力 / 出力) | 1問の呼び出しの回数 | 1問の費用 | LLM の時間 P50 / P95 |
|---|---|---|---|---|---|
| `billing-inquiry-agent` | gpt-6-luna。引用の確かめに落ちたら gpt-6.1-sol | 5,641 / 262 | 1.74 | 約 $0.001(sol での答え直しは 約 $0.023。24 問に 1 問) | 5.2 / 10.2 秒 |
| `revenue-assurance-agent` | gpt-6.1-sol | 5,736 / 296 | 1.37 | 約 $0.026 | 14.7 / 18.5 秒 |
| `dispute-triage-agent` | gpt-6-luna | 記録なし | 候補 403 件に 24 回(79 秒) | 記録なし | — |

出どころ:費用と時間は2つの agent での回(`evidence/copilot/2026-12-16-two-agents.md`、31 問 × 2)。トークンと呼び出しの回数は分ける前の1つのモデルでの回(`evidence/copilot/2026-12-16-model-comparison.md`、`evidence/eval/2026-12-15.md`)なので、掛け合わせても費用の列にはならない。苦情の判定は `evidence/disputes/2026-12-16-complaint-link.md`。単価は `services/src/racopilot/copilot/llm.py` の `PRICES`。往復を減らした後(`evidence/copilot/2026-12-16-recommend-only.md` の 3 回目)、請求の問い合わせは 1〜2 回の呼び出しで 3.9 / 6.6 秒。費用は分け直していないが、同じか下がる見込み。

### 同時に 400 人

API 1 プロセスで答えを同時に 32 本、1分に 160〜180 問、エラー 0。なので 400 人には API が **約 13 プロセス**(`evidence/load/2026-12-16-copilot-50.md`)。答えの時間のほとんどは LLM を待つ時間なので、効くのは機械の台数ではなくプロセスの数。

### 1か月の費用(仮定)

**仮定:** 400 人 × 1日 30 問 = 12,000 問。8 割が請求の問い合わせ、2 割が収益保証の調査。1か月 30 日。

| | 1日の答え | 1問の費用 | 1日 | 1か月 |
|---|---|---|---|---|
| 請求の問い合わせ | 9,600 | 約 $0.001 | 約 $10 | 約 $290 |
| 収益保証 | 2,400 | 約 $0.026 | 約 $62 | 約 $1,870 |
| **合計** | 12,000 | | **約 $72** | **約 $2,160** |

### 注意

- 費用は割合で決まる。全部が収益保証なら1か月 約 $9,400、全部が請求の問い合わせなら 約 $360。
- sol での答え直しは、測った割合で1日 約 $9 増える。
- 苦情の判定は入れていない(トークンの費用を記録していない)。
- 評価は、release の関門1回で 約 $2〜4 かかる。
- 400 人の試験はしていない: 400 人は 50 人の試験からの見積もりで、その試験は agent を分ける前で、どの答えも sol だった。測り直していない。
- LLM の上限には当たっていない。sol だけで休みなく使うと1分に 約 3,300 回、約 2,000 万トークンになりうる。本番の前に契約の上限を確かめる。
- 単価は第三者の集計で、OpenAI の価格のページとの照合はまだ。
