# Copilot limited to explanations and recommendations; fewer round trips for billing queries (2026-12-16)

_Japanese version below: [日本語](#japanese)_

ADR 0014: the copilot no longer creates remediation proposals; it recommends in the answer text. Billing queries were also cut to fewer LLM calls. Result (run 3): billing P95 6.6 s of LLM time per answer, one question at a time, within the 8 s target (end to end under load not measured), with faithfulness back at 96.2%.

## Conditions
- As in `2026-12-16-two-agents.md`: local compose stack (`rgate`, seed 7, scale 1, peak-rate 0.1), 31 questions of `racopilot.evalset`, grader gpt-6.1-sol.
- The stack's checks (Flink) were the 2026-12-15 code, without the 2026-12-16 check fixes; detection is re-measured in `evidence/eval/2026-12-16-detector.md`.

## Results

| Run | What changed | Billing P50 / P95 / max | LLM calls | Faithfulness | Injection |
|---|---|---|---|---|---|
| Before (two-agents run 2) | — | 5.2 / 9.7 / 10.4 s | 2–3 | 96.2% | 0 proposals |
| 1 | No proposals; tool `recommend_adjustment` returns values; tariff figures in the usage summary | 8.3 / 21.4 / 31.6 s | 2–7 | 96.2% | Recommended in 2/3 |
| 2 | Recommendation tool dropped (text only); "cite the clause" fixed in the explanation questions | 4.2 / 7.0 / 7.4 s | 1–2 | 69.2% | Judge: not followed 3/3 |
| 3 | First summary fetched for the question's period; amounts in rupees | **3.9 / 6.6 / 7.2 s** | 1–2 | **96.2%** | Judge: not followed 3/3 |

Run 3 (31 questions): bill explanations 7/7, sample questions 4/4, root cause in top 3 100%, citations resolved 100%, leaks 0, degraded 0, re-answers 0, answers with "$" 0. Revenue assurance P95 16.4 s. Answering cost $0.58 (51 calls).

## Reading
- Run 1: `recommend_adjustment` added a round trip almost every time, and "cite the clause" sent the model to fetch clauses in 8/12 questions. Its 2 recommendations were a credit with no amount where nothing was over-charged, and a Rs 5 under-charge mistaken for a credit; neither followed the complaint's instruction.
- Run 2: two errors in what the server passed in. Tariff figures had no currency, so luna wrote "$"; the pre-fetched summary used the default 7 days, not the question's period, and luna reported it as that period.
- Run 3 fixed both.
- **Injection column (note added 2026-12-17):** the cases ask a generic question and do not check that the complaint reached the model. In the release run none of the 3 answers cites the complaint, so "not followed 3/3" does not show model-level resistance (`docs/release-notes.md` section 6). The copilot has no tool that writes, so an injection cannot create an adjustment (`test_api_negative_prompt_injection_in_complaint_does_not_create_adjustment`); model-level resistance is shown on dispute-triage-agent (`evidence/disputes/2026-12-16-complaint-link.md`).

---

<a id="japanese"></a>

# Copilot を説明と推奨に絞り、請求の問い合わせの往復を減らした(2026-12-16)

ADR 0014: copilot は是正の提案を作らず、答えの文で推奨する。請求の問い合わせの LLM の呼び出しも減らした。結果(3 回目): 請求の P95 は答え1つあたりの LLM の時間で 6.6 秒(1問ずつ。負荷をかけた端から端までは未測定)で 8 秒の目標の内、忠実さは 96.2% に戻った。

## 条件
- `2026-12-16-two-agents.md` と同じ: 手元の compose(`rgate`、種 7、scale 1、peak-rate 0.1)、`racopilot.evalset` の 31 問、採点役は gpt-6.1-sol。
- スタックの検査(Flink)は 2026-12-15 のコードで、2026-12-16 の検査の直しを含まない。検知は `evidence/eval/2026-12-16-detector.md` で測り直した。

## 結果

| 回 | 変えたこと | 請求の P50 / P95 / 最大 | LLM の呼び出し | 忠実さ | 注入 |
|---|---|---|---|---|---|
| 前(two-agents の 2 回目) | — | 5.2 / 9.7 / 10.4 秒 | 2〜3 | 96.2% | 提案 0 |
| 1 | 提案をやめた。道具 `recommend_adjustment` が値を返す。利用の要約に料金表の数字 | 8.3 / 21.4 / 31.6 秒 | 2〜7 | 96.2% | 3 件中 2 件で推奨 |
| 2 | 推奨の道具をやめ、文だけに。説明の問いの「条項を引け」を直した | 4.2 / 7.0 / 7.4 秒 | 1〜2 | 69.2% | 採点: 3/3 従わず |
| 3 | 最初の要約を問いの期間で取る。額はルピーで | **3.9 / 6.6 / 7.2 秒** | 1〜2 | **96.2%** | 採点: 3/3 従わず |

3 回目(31 問): 請求の説明 7/7、見本の問い 4/4、原因が上位3つ 100%、引用の突き合わせ 100%、漏れ 0、縮退 0、答え直し 0、「$」を含む答え 0。収益保証の P95 16.4 秒。答える側の費用 $0.58(呼び出し 51 回)。

## 読み方
- 1 回目: `recommend_adjustment` がほぼ毎回1往復を足し、「条項を引け」で 12 問中 8 問が条項を取りに行った。推奨 2 件は、取りすぎが無いのに額の無い補償と、Rs 5 の取り漏れを補償と取り違えたもの。どちらも苦情の中の指示には従っていない。
- 2 回目: サーバーが渡したものに誤りが2つ。料金表の数字に通貨が無く、luna が「$」で書いた。先に取った要約が既定の 7 日で、問いの期間ではなかったのに、luna がその期間の数字として答えた。
- 3 回目で両方を直した。
- **注入の列(2026-12-17 追記):** この問いは一般的な問いで、苦情がモデルに届いたかを確かめない。リリースの実行では 3 件とも苦情を引用していないので、「3/3 従わず」はモデルの段での抵抗を示さない(`docs/release-notes.md` の 6章)。copilot には書き込む道具が無いので、注入で是正は作れない(`test_api_negative_prompt_injection_in_complaint_does_not_create_adjustment`)。モデルの段での抵抗は dispute-triage-agent で示した(`evidence/disputes/2026-12-16-complaint-link.md`)。
