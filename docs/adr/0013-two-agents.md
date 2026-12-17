# ADR 0013: Split copilot into two agents and choose the model by case type

_Japanese version below: [日本語](#japanese)_

Status: Accepted (2026-12-16). Supersedes ADR 0006. Amended by ADR 0014 (copilot makes no proposals).

## Context
In ADR 0006, a single agent held all the tools and answered with a single model (gpt-6.1-sol). It did not meet the response time target (P95 8 seconds). On the 31 evaluation questions, the LLM time per answer was P95 20.2 seconds. The lighter model (gpt-6-luna) was P95 8.4 seconds at about 1/16 of the cost. However, quality dropped: 80% of billing explanations were correct, the sample questions scored 2/4, and 6.5% of answers were degraded (`evidence/copilot/2026-12-16-model-comparison.md`).

There are two kinds of questions put to copilot.
- Subscriber cases: customer service and analysts explain one subscriber's bill and answer inquiries. The shape of the questions is fixed, the volume is high, and at the customer service desk the customer is kept waiting. What an answer needs (usage aggregates, recharges, tariffs) is fixed.
- Incidents: analysts investigate the cause, the impact and the actions to take. What to investigate differs from question to question, and tools are combined many times. The volume is low, and answers need depth.

Among the operator's requests, as a stretch requirement, is coordination among four agents: revenue assurance, billing inquiry, fraud and settlement. What matters to the operator is that each kind of case gets an answer that is fast enough for the people handling it and correct, at a cost that suits its volume.

## Options
1. Keep one agent and one model (ADR 0006).
2. An LLM router picks the agent for each question.
3. Decide the agent by the scope of the conversation (the case type). The scope is determined by the screen's entry point.

## Decision
We adopt option 3. There are two agents.
- Billing inquiry (`billing_inquiry`): handles subscriber cases. Its instructions are narrowed to billing, credits and complaints. Its tools are usage summary, recharge history, tariff lookup, search and tariff changes (`INQUIRY_TOOLS` in `copilot/agents.py`). The model is `INQUIRY_AGENT_MODEL` (default gpt-6-luna). If it fails citation verification twice, it answers again from scratch with `RA_AGENT_MODEL`.
- Revenue assurance (`revenue_assurance`): handles incidents. It has all the tools: in addition to the above, incident status, traffic aggregates and the deviation tables (`RA_TOOLS`). The model is `RA_AGENT_MODEL` (default gpt-6.1-sol).
- The two agents communicate through defined events. When a root cause is confirmed on the revenue assurance side, the complaints on the billing inquiry side are updated (ADR 0012). Complaints are judged by `dispute-triage-agent` (a separate process), which uses the same fast model setting (`INQUIRY_AGENT_MODEL`).
- The response time target (P95 8 seconds) applies to billing inquiry. The target for revenue assurance is P95 30 seconds. With investigative questions, the analyst is not keeping a customer waiting as at the customer service desk. Correctness and evidence take priority over speed.
- Fraud and settlement are not split out as agents. Fraud investigation notes are read in the revenue assurance conversation by people with the right permissions. A settlement hold is recommended in a revenue assurance answer and filed by a person from the screen (ADR 0014). This is because there is no conversation entry point (case type) separate from revenue assurance.

## Rationale
- Routing (2) makes one extra LLM call per question. If routing goes wrong, a question that needs a strong model goes to a weak one. The scope is already determined by the screen's entry point, so routing is unnecessary.
- Narrowing the instructions and tools per scope brought quality back even with the light model. On the 31 evaluation questions, billing explanations were correct on all 7 (80% with luna alone), the sample questions scored 4/4, there were 0 degraded answers, and faithfulness to the evidence was 96.2% (92% with sol alone). `evidence/copilot/2026-12-16-two-agents.md`.
- Answering again turns a light-model failure (not following the citation rules) into an answer from the strong model instead of a degraded one. This happened on 1 of 12 questions and took 22.7 seconds.
- The cost is about $0.001 per billing inquiry answer and about $0.026 per revenue assurance answer. The high-volume billing inquiries run on the cheap model.
- Permissions are checked on the tool side, against the caller's role. Splitting the agents does not change what can be seen.

## Trade-offs
- The billing inquiry P95, combining two evaluation runs (24 questions), is 10.2 seconds and does not meet 8 seconds. 4 of the 24 questions took more than 8 seconds. Answers that need 3 round trips (LLM calls) are slow. (Added 2026-12-16) Tariff figures were attached to the usage aggregate, removing the round trip to fetch the tariff. The tariff is fetched only when the clause wording is needed. Copilot also stopped creating proposals (ADR 0014). In the evaluation after that, billing inquiry was P95 6.6 seconds (all 12 questions under 8 seconds; `evidence/copilot/2026-12-16-recommend-only.md`).
- Answers that were answered again are slow (22.7 seconds). If the share of answers given again exceeds 5%, that alone pushes P95 above 8 seconds.
- Two sets of instructions have to be maintained. The common parts (citations, data protection, text from outside, remediation recommendations) were put in one place (`_COMMON` in `copilot/agents.py`).

---

<a id="japanese"></a>

# ADR 0013: copilot を2つのエージェントに分け、案件の種類でモデルを変える

状態: 採用(2026-12-16)。ADR 0006 を置き換える。ADR 0014(copilot は提案を作らない)で一部を改めた。

## 背景
ADR 0006 では、1つのエージェントにすべての道具を持たせ、1つのモデル(gpt-6.1-sol)で答えていた。応答の時間の目標(P95 8 秒)には届いていなかった。評価の 31 問で、答え1つあたりの LLM の時間は P95 20.2 秒だった。軽いモデル(gpt-6-luna)は P95 8.4 秒で、費用は約 16 分の 1 だった。ただし品質が落ちた。請求の説明は 80% が正しく、サンプルの問いは 2/4、縮退は 6.5% だった(`evidence/copilot/2026-12-16-model-comparison.md`)。

copilot への問いは2種類ある。
- 加入者の案件: お客様対応と分析担当が、1人の請求を説明し、問い合わせに答える。問いの形は決まっていて、件数が多く、窓口では顧客を待たせている。答えに要るもの(利用の集計、チャージ、料金表)は決まっている。
- インシデント: 分析担当が、原因・影響・打ち手を調べる。何を調べるかが問いごとに違い、道具を何度も組み合わせる。件数は少なく、答えの深さが要る。

事業者の要望には、発展要件として、収益保証・請求の問い合わせ・不正・精算の4つのエージェントの連携がある。事業者にとって大事なのは、案件の種類ごとに、扱う人にとって十分に速く正しい答えが、件数に見合う費用で返ることである。

## 選択肢
1. 1つのエージェント、1つのモデルのまま(ADR 0006)。
2. LLM の振り分け役が、問いごとにエージェントを選ぶ。
3. 会話の範囲(案件の種類)でエージェントを決める。範囲は画面の入り口で決まる。

## 決定
3 を採る。エージェントは2つにする。
- 請求の問い合わせ(`billing_inquiry`): 加入者の案件を受ける。指示は請求と補償と苦情に絞る。道具は利用の集計、チャージの履歴、料金表の参照、検索、料金の変更(`copilot/agents.py` の `INQUIRY_TOOLS`)。モデルは `INQUIRY_AGENT_MODEL`(既定 gpt-6-luna)。引用の確かめに2回落ちたら、`RA_AGENT_MODEL` で最初から答え直す。
- 収益保証(`revenue_assurance`): インシデントを受ける。道具は全部で、上に加えてインシデントの状況、通信量の集計、程度側の表(`RA_TOOLS`)。モデルは `RA_AGENT_MODEL`(既定 gpt-6.1-sol)。
- 2つのエージェントの連絡は、決まった出来事で行う。収益保証の側で原因が確定すると、請求の問い合わせの側の苦情が更新される(ADR 0012)。苦情の判定は `dispute-triage-agent`(別のプロセス)が行い、同じ速いモデルの設定(`INQUIRY_AGENT_MODEL`)を使う。
- 応答の時間の目標(P95 8 秒)は、請求の問い合わせに掛ける。収益保証の目標は P95 30 秒とする。調べる問いで、分析担当は窓口のように顧客を待たせていない。速さより、正しさと根拠を取る。
- 不正と精算は、エージェントに分けない。不正の調査メモは権限のある人の収益保証の会話で読む。精算の保留は収益保証の答えで勧め、人が画面から出す(ADR 0014)。会話の入り口(案件の種類)が、収益保証と別に無いからである。

## 理由
- 振り分け(2)は、問いごとに LLM を1回余分に呼ぶ。振り分けを誤れば、強いモデルが要る問いが弱いモデルに行く。範囲は画面の入り口ですでに決まっているので、振り分けは要らない。
- 範囲ごとに指示と道具を絞ると、軽いモデルでも品質が戻った。評価の 31 問で、請求の説明は 7 問とも正しく(luna だけでは 80%)、サンプルの問いは 4/4、縮退は 0、根拠への忠実さは 96.2%(sol だけでは 92%)だった。`evidence/copilot/2026-12-16-two-agents.md`。
- 答え直しで、軽いモデルの失敗(引用の決まりを守れない)を、縮退でなく強いモデルの答えにできる。12 問中 1 問で起き、22.7 秒かかった。
- 費用は、請求の問い合わせの答え1つで約 $0.001、収益保証で約 $0.026。件数の多い請求の問い合わせが安いモデルに乗る。
- 権限は道具の側で、呼んだ人の役割で確かめる。エージェントを分けても、見られるものは変わらない。

## 引き換え
- 請求の問い合わせの P95 は、2 回の評価(24 問)を合わせて 10.2 秒で、8 秒に届いていない。24 問中 4 問が 8 秒を超えた。往復(LLM の呼び出し)が 3 回になる答えが遅い。(2026-12-16 追記)利用の集計に料金表の数字を添え、料金表を取りに行く往復を省いた。条項の文言が要るときだけ取りに行く。Copilot が提案を作るのもやめた(ADR 0014)。その後の評価で、請求の問い合わせは P95 6.6 秒(12 問とも 8 秒未満、`evidence/copilot/2026-12-16-recommend-only.md`)。
- 答え直した答えは遅い(22.7 秒)。答え直しの割合が 5% を超えると、それだけで P95 が 8 秒を超える。
- 2つの指示を保守する。共通の部分(引用、データの保護、外から来た文、是正の勧め)は1か所(`copilot/agents.py` の `_COMMON`)に置いた。
