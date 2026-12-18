# Architecture decision records

_Japanese version below: [日本語](#japanese)_

Status details are at the top of each record.

| ADR | Decision | Status |
|---|---|---|
| [0001](0001-detect-on-arrival.md) | Detection is triggered by the arrival of records | Accepted |
| [0002](0002-flink.md) | Run the on-arrival checks on Apache Flink | Accepted; state narrowed by 0011 |
| [0003](0003-definite-and-degree.md) | Split detection into definite checks and deviation checks, and rank deviations without thresholds | Accepted |
| [0004](0004-masking-at-intake.md) | Mask at intake, and keep the reverse lookup table in a separate vault | Accepted |
| [0005](0005-two-stores.md) | Separate the analytics store (ClickHouse) from the operational store (PostgreSQL) | Accepted |
| [0006](0006-single-agent.md) | The copilot is a single agent equipped with tools | Superseded by 0013, 0014 |
| [0007](0007-search-split.md) | Put keyword search and semantic search in separate components | Accepted |
| [0008](0008-existing-alarms.md) | Replace the existing 150+ alarm types with on-arrival checks, migrated one by one (assumption) | Accepted (assumption) |
| [0009](0009-one-per-function.md) | The prototype runs one instance per function | Accepted |
| [0010](0010-llm-openai.md) | The copilot's LLM is OpenAI's GPT, called directly with an API key | Accepted |
| [0011](0011-bounded-subscriber-state.md) | Per-subscriber checks drop state that is no longer needed and keep only a short window's worth | Accepted |
| [0012](0012-complaint-link.md) | Propagate a confirmed root cause to the matching complaints (candidates from a deterministic process, judgment by dispute-triage-agent) | Accepted |
| [0013](0013-two-agents.md) | Split copilot into two agents and choose the model by case type | Accepted; amended by 0014 |
| [0014](0014-copilot-recommends-only.md) | Copilot stops at explaining and recommending; remediation proposals are submitted by a person from the form on the screen | Accepted |
| [0015](0015-llm-loop-without-framework.md) | Run the copilot's tool loop in our own code, without an agent framework | Accepted |
| [0016](0016-llm-guard-and-injection.md) | Guard LLM input and output with deterministic checks, and contain prompt injection rather than detect it | Accepted |
| [0017](0017-remediation-approval-and-execution.md) | Remediation needs separate approvers within role limits, and is executed idempotently in batches with reconciliation | Accepted |
| [0018](0018-deterministic-incidents-and-causes.md) | Group alarms into incidents and rank causes with deterministic rules, not the LLM | Accepted |
| [0019](0019-working-assumptions.md) | How data arrives, and the working assumptions to confirm with the operator | Accepted as working assumptions |

---

<a id="japanese"></a>

# 設計の判断の記録(ADR)

状態の詳しいことは、各記録の頭にある。

| ADR | 決めたこと | 状態 |
|---|---|---|
| [0001](0001-detect-on-arrival.md) | 検知は記録の到着をきっかけに動かす | 採用 |
| [0002](0002-flink.md) | 到着時の検査は Apache Flink で動かす | 採用。状態は 0011 で絞った |
| [0003](0003-definite-and-degree.md) | 検知を確定側と程度側に分け、程度側は線を引かずに並べる | 採用 |
| [0004](0004-masking-at-intake.md) | マスクは取り込みで行い、元に戻す表は別の保管庫に置く | 採用 |
| [0005](0005-two-stores.md) | 分析用のストア(ClickHouse)と業務のストア(PostgreSQL)を分ける | 採用 |
| [0006](0006-single-agent.md) | copilot は1つのエージェントにツールを持たせる | 0013・0014 で置き換え |
| [0007](0007-search-split.md) | 言葉の検索と意味の検索を、別のコンポーネントに置く | 採用 |
| [0008](0008-existing-alarms.md) | 既存の 150 種類以上のアラームは、到着時の検査に1つずつ移して置き換える(仮定) | 採用(仮定の上) |
| [0009](0009-one-per-function.md) | 試作は機能ごとに1つずつ動かす | 採用 |
| [0010](0010-llm-openai.md) | copilot の LLM は OpenAI の GPT を、API キーで直接呼ぶ | 採用 |
| [0011](0011-bounded-subscriber-state.md) | 加入者ごとの検査は、要らなくなった状態を捨て、短い窓の分だけ持つ | 採用 |
| [0012](0012-complaint-link.md) | 確定した原因を、合う苦情に伝える(候補は決まった処理、判定は dispute-triage-agent) | 採用 |
| [0013](0013-two-agents.md) | copilot を2つのエージェントに分け、案件の種類でモデルを変える | 採用。0014 で一部改めた |
| [0014](0014-copilot-recommends-only.md) | Copilot は説明と勧めまでにし、是正の提案は画面の欄から人が出す | 採用 |
| [0015](0015-llm-loop-without-framework.md) | copilot のツールの往復は、エージェントのフレームワークを使わず自前のコードで回す | 採用 |
| [0016](0016-llm-guard-and-injection.md) | LLM の入出力は決まった検査で守り、指示の注入は見つけるのではなく閉じ込める | 採用 |
| [0017](0017-remediation-approval-and-execution.md) | 是正は役割ごとの上限の中で別の人が承認し、実行は二重にならない形でバッチに分けて行い、突き合わせる | 採用 |
| [0018](0018-deterministic-incidents-and-causes.md) | アラームのまとめと原因の順位は、LLM ではなく決まった規則で出す | 採用 |
| [0019](0019-working-assumptions.md) | データの届き方と、事業者に確かめる仮の前提 | 仮の前提として採用 |
