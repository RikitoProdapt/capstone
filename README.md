# Revenue Assurance Copilot (prepaid billing revenue assurance)

_Japanese version below: [日本語](#japanese)_

A prototype that detects under-charging and over-charging in a telecom operator's prepaid billing from the records it receives, groups them into incidents, shows cause and impact,
answers RA analysts' questions with evidence, and carries out credits and tariff rollbacks through an approval flow. The brief is
`references/AI-Powered_Telecom_Prepaid_Billing_and_Revenue_Assurance_Copilot.pdf`.

## Assessment guide

Where to find what the client's engineering, security and operations teams need to judge production readiness.

| Topic | Document |
|---|---|
| Target production architecture and prototype architecture, trust boundaries, where clear data exists | `docs/architecture.md` (scaling, and charging decisions under 50 ms (design), in `docs/scaling.md`) |
| Design of the Requirement 2 items not built (usage fraud patterns, fraud and partner settlement agents, daily revenue forecasting per circle) | `docs/design-not-built.md` |
| Architecture decision records | `docs/adr/` (19 ADRs) |
| Scope matrix (built / partial / stub / not built / design only), release notes, known issues, test evidence summary, residual risk register, exceptions and limitations | `docs/release-notes.md` |
| Non-functional requirements: handling and measured results | `docs/nfr.md` |
| Business case, goals and KPIs | `docs/business-case.md` |
| Capacity, token and cost estimates | `docs/capacity-cost.md` |
| Where AI is used, and answers to expected questions | `docs/qa.md` |
| Seeded vulnerability: procedure and record format | `docs/vulnerability-response.md` |
| Evidence pack | `evidence/`: `eval/` (AI quality), `copilot/` (copilot quality and latency), `detection/` (alarm to incident), `load/` (load tests), `failures/` (LLM, vector DB, Kafka outages), `drills/` (recovery drill), `leakage/` (leak sweep), `adjustments/` (single and bulk credits, and a bulk credit on the current data), `disputes/` (complaint linkage), `requirements/` (requirements trace, snapshot of 2026-12-15). CI runs, including the blocked ones, are listed in `docs/release-notes.md` section 4 |
| Security negative tests: each attempt, its result and its audit record | `evidence/security/` |
| Release-run gate records: per-gate summaries and artefacts of a CI release run (evaluation rows and report, leak sweep) | `evidence/ci/` |
| API | `docs/api.md` (contracts in `docs/contracts.md`) |
| Presentation deck | `presentation/Revenue_Assurance_Copilot.pdf` |
| Screenshots | `screenshots/` |

## Contents

| Location | Contents |
|---|---|
| `pipeline/` | Intake and masking (Flink intake) and revenue assurance checks (Flink checks). Java |
| `services/` | Writing to the stores (loader), detection (grouping, causes, impact), search, copilot, API, remediation execution, vault, evaluation. Python |
| `console/` | Screens (incidents, impact, bill explanation, approvals, copilot, operations). TypeScript |
| `simulator/` | Stub of the operator side (data generator and sender, online charging system stub). Not present in production. Rust and Python |
| `store/` | PostgreSQL migrations (Flyway) and ClickHouse tables |
| `deploy/` | compose (`deploy/compose.yaml`), Docker images, Azure tools (`deploy/azure/README.md`) |
| `ci/` | Release gates (`ci/gates.py`) and their tools |
| `docs/` | Architecture diagram (`architecture.md`), ADRs (`adr/`), API (`api.md`), contracts (`contracts.md`), scaling (`scaling.md`) |
| `evidence/` | Dated records (measurements, outage simulations, leak sweeps, requirement traceability) |

### What is in this repository besides the submission

- `_scratch/`: working notes kept during development. Not part of the submission; where they differ from `docs/`, `docs/` is authoritative.
- `references/`: the brief (`AI-Powered_Telecom_Prepaid_Billing_and_Revenue_Assurance_Copilot.pdf`).
- `CLAUDE.md` and `AGENTS.md`: instructions for the AI coding assistants used during development (`AGENTS.md` is a copy of `CLAUDE.md`). They do not affect the system.
- `presentation/Revenue_Assurance_Copilot.pdf`: the deck as presented on 2026-12-17. For limits and exact measurement conditions, `docs/release-notes.md` and `docs/nfr.md` are authoritative
  (for example, 28k/s for the checks is a peak while draining a backlog for a few minutes; with all stages running together the checks ran at 11–16k/s, and no sustained 20k/s run exists).

## Run it (local Docker)

Requirements: Docker (compose v2), bash and Python 3 to run the system. To run the test suites: Python 3.12 and [uv](https://docs.astral.sh/uv/), Java 17 and Maven, Node 22.
Rust is needed only to run the data generator directly (below); `ci/stack_up.sh` builds and runs it inside containers.

```bash
ci/stack_up.sh
```
Starts all components, generates the test data volume (about 7,000 subscribers, about 100,000 records in total, 5 incidents with ground truth), sends it to the intake and
Kafka, and waits until detection settles (10–15 minutes). Keys are created in `.secrets/` (`deploy/secrets.sh`); users and their passwords are written to
`.secrets/demo-users.json` by the `seed` job.

- In the cloud development container (where outbound HTTPS goes through a proxy), run `dev/images.sh` first: it adds the proxy's certificate to the base images so the
  image builds can download dependencies. On a normal machine `ci/stack_up.sh` alone is enough.
- Screens: http://localhost:8080 . Sign in with a user ID and password from `.secrets/demo-users.json` (sample users per role).
- To use an LLM for the copilot, pass `OPENAI_API_KEY` before starting (without it, the copilot answers in degraded mode). The model is set per agent: subscriber cases (billing inquiries) use `INQUIRY_AGENT_MODEL` (gpt-6-luna if empty); incidents (revenue assurance) and re-answers use `RA_AGENT_MODEL` (gpt-6.1-sol if empty). `services/src/racopilot/copilot/agents.py`, ADR 0013.
- Stop: `docker compose -f deploy/compose.yaml down` (add `-v` to delete the data too).

## Tests

```bash
python3 ci/gates.py --only functional
```
```bash
python3 ci/gates.py --only security
```
```bash
python3 ci/gates.py --only ai_quality
```
- functional: all unit and integration tests (Java, Python, screens), and an e2e test that passes generated data through intake and checks. The test
  PostgreSQL and ClickHouse (`dev/up.sh`) and the e2e data (`.work/ci-data`) are prepared automatically if missing.
- security: static analysis, dependency and secret scanning, leak tests, permission negative tests.
- ai_quality: against a running environment (`ci/stack_up.sh` above), compares detection with the ground-truth table (`ci/truth_check.py`), evaluates the copilot on
  a labelled set (`racopilot.evalset`; needs an LLM key; for the detection layer only, `--detector-only` measures without calling the LLM), and sweeps the three exits for clear data (`ci/leak_sweep.sh`).
- Records go to `.work/ci/<run ID>/` (not in git).

### Load, failure and drill tests

These were run by hand against a running stack (local compose or the Azure VM), following the method written in each record under `evidence/` (`load/`, `failures/`,
`drills/`, `detection/`). The repository contains the tools they used, but not a single script per test:
- `python -m opsim.inject` (in `simulator/`): injects faults (tariff error, record drop, duplicate, partner gap, fraud) into the continuous sender and reports time to detection.
- `ci/copilot_probe.py`: asks the running copilot the sample questions and reports answer time and status.
- `dev/compose.bench.yaml`: brings up the receiving side (Kafka, intake, checks) locally to measure throughput.
- `evidence/disputes/2026-12-16-triage_measure.py` and `evidence/copilot/2026-12-16-route_latency.sql`: the measurement scripts of those two records.

## Regenerate the data

```bash
cd simulator && uv run python -m opsim.generate --seed 7 --peak-rate 0.1
```
This builds the Rust sender (`simulator/engine`) with cargo on first use. The same seed produces the same bytes. Volume is set by `--scale` (multiplier for subscribers and complaints) and `--peak-rate` (records per second in the busiest hour of the week).
`--peak-rate 0.1` is the test volume (about 100,000 records; the default of `ci/stack_up.sh`), used by every test, evaluation, drill and screenshot in `evidence/` and `screenshots/`
unless the record says otherwise. Without `--peak-rate`, the generator uses its default of 50, the large-volume variant (about 35 million usage records; `simulator/README.md`).
Source data is `data/raw` (bitext, telco-churn) and the aggregated Milan pattern `data/derived/milano_pattern.json`.

## Release flow

- Daily work is merged into `develop`. Only PRs from `release/<datetime>` branches cut from `develop` go into `main`.
- On a PR, GitHub Actions (`.github/workflows/release-gates.yml`) runs the three gates. The rule we follow is to merge only changes that pass all of them; GitHub does not enforce it (no branch protection on this plan; `docs/release-notes.md` section 6).
- What goes into `main` is deployed to staging (an Azure VM) (`.github/workflows/deploy-staging.yml` → `deploy/azure/deploy.sh`).

## Where we extended the brief's fields

For the detailed formats, see `docs/contracts.md` (what the operator side sends, chapter 4; masked records, chapter 5) and `docs/api.md`.

- **Usage records**: to the brief's fields (`msisdn`, `service`, `start_time`, `duration_or_volume`, `cell_id`, `tariff_id`, `rated_amount`,
  `gt_incident_id`) we added `record_id` (the deduplication key), `imsi`, `imei`, `rating_group` (the charging category; it also sets the unit), and
  `partner_id` (the roaming partner). `duration_or_volume` became `quantity` (unit per `rating_group`).
  Records arrive as files per mediation device (two formats: CSV and fixed-width), with header and trailer lines carrying device, sequence number and record count (to check for sequence gaps and count
  mismatches). An empty `rated_amount` means unrated. `gt_incident_id` is used only for evaluation and is stripped at intake.
- **Recharges**: the brief's fields as they are (`recharge_id`, `msisdn`, `channel`, `amount`, `balance_before`, `balance_after`, `timestamp`).
- **Remediation (audit)**: to the brief's fields we added `kind` (credit, tariff rollback, settlement hold), evidence (`evidence`), rollback method (`rollback_plan`),
  role and time per approval, status per target, reconciliation result, and reversal. We added the status `failed` (the online charging system refused, and nothing
  was executed).
- **Other generated data**: partner settlement files, mediation and online charging system logs, subscriber register, reference tables (number ranges, cells, network devices),
  complaints (text and email), tariff documents (PDF), initial state of the online charging system stub, the ground-truth table, and a list of the planted clear values.

---

<a id="japanese"></a>

# Revenue Assurance Copilot(プリペイド課金の収益保証)

通信事業者のプリペイド課金で起きる取り漏れ・取りすぎを、届いた記録から検知してインシデントにまとめ、原因と影響を示し、
分析担当の質問に根拠つきで答え、承認の流れを通して補償や料金の巻き戻しを行う試作。課題文は
`references/AI-Powered_Telecom_Prepaid_Billing_and_Revenue_Assurance_Copilot.pdf`。

## 評価の手引き

事業者の開発・セキュリティ・運用の担当が、本番に出せるかを判断するのに要るものの置き場所。

| 話題 | 文書 |
|---|---|
| 本番の目標の構成と試作の構成、信頼の境界、平文のデータがある所 | `docs/architecture.md`(規模と、50 ms 以内の課金判定(設計)は `docs/scaling.md`) |
| 作っていない Requirement 2 の項目の設計(利用の不正の型、不正と相手先の精算のエージェント、地域ごとの日々の収益の予測) | `docs/design-not-built.md` |
| 設計の判断の記録 | `docs/adr/`(ADR 19 本) |
| 範囲の表(作った / 一部 / 代役 / 作っていない / 設計だけ)、リリースノート、既知の問題、試験の証拠のまとめ、残るリスク、例外と制限 | `docs/release-notes.md` |
| 非機能要件の扱いと測った結果 | `docs/nfr.md` |
| 事業の見込み、目標と KPI | `docs/business-case.md` |
| 台数・トークン・費用の見積もり | `docs/capacity-cost.md` |
| AI を使う所と、想定される質問への答え | `docs/qa.md` |
| 仕込まれた脆弱性: 手順と記録の形 | `docs/vulnerability-response.md` |
| 証拠 | `evidence/`: `eval/`(AI 品質)、`copilot/`(copilot の品質と時間)、`detection/`(アラームからインシデントまで)、`load/`(負荷の試験)、`failures/`(LLM・ベクトル DB・Kafka の障害)、`drills/`(復旧の訓練)、`leakage/`(漏れの見回り)、`adjustments/`(単発と一括の補償と、いまのデータでの一括の補償)、`disputes/`(苦情の結び付け)、`requirements/`(要件の突き合わせ。2026-12-15 時点の写し)。止まった実行を含む CI の実行は `docs/release-notes.md` の 4章 |
| セキュリティの否定テスト: 試みごとの結果と監査の記録 | `evidence/security/` |
| リリースの実行の関門の記録: CI のリリースの実行の関門ごとのまとめと成果物(評価の行と報告、漏れの見回り) | `evidence/ci/` |
| API | `docs/api.md`(取り決めは `docs/contracts.md`) |
| 発表の資料 | `presentation/Revenue_Assurance_Copilot.pdf` |
| 画面の写し | `screenshots/` |

## 中身

| 場所 | 中身 |
|---|---|
| `pipeline/` | 取り込みとマスク(Flink の intake)、収益保証の検査(Flink の checks)。Java |
| `services/` | ストアへの書き込み(loader)、検知(まとめ・原因・影響)、検索、copilot、API、是正の実行、保管庫、評価。Python |
| `console/` | 画面(インシデント、影響、請求の説明、承認、copilot、運用)。TypeScript |
| `simulator/` | 事業者側の代役(データの生成と送り手、課金システムの代役)。本番には無い。Rust と Python |
| `store/` | PostgreSQL の版(Flyway)と ClickHouse の表 |
| `deploy/` | compose(`deploy/compose.yaml`)、Docker のイメージ、Azure の道具(`deploy/azure/README.md`) |
| `ci/` | リリースの関門(`ci/gates.py`)と、その道具 |
| `docs/` | 構成図(`architecture.md`)、ADR(`adr/`)、API(`api.md`)、取り決め(`contracts.md`)、規模(`scaling.md`) |
| `evidence/` | 日付つきの記録(測定、障害の模擬、漏れの見回り、要件の突き合わせ) |

### 提出物のほかに、このリポジトリにあるもの

- `_scratch/`: 開発のあいだの作業のメモ。提出物ではない。`docs/` と食い違うところは `docs/` を正とする。
- `references/`: 課題文(`AI-Powered_Telecom_Prepaid_Billing_and_Revenue_Assurance_Copilot.pdf`)。
- `CLAUDE.md` と `AGENTS.md`: 開発に使った AI のコーディング支援への指示(`AGENTS.md` は `CLAUDE.md` の写し)。システムの動きには関わらない。
- `presentation/Revenue_Assurance_Copilot.pdf`: 2026-12-17 に発表したときの資料。制限と測った条件の正確なところは、`docs/release-notes.md` と `docs/nfr.md` を正とする
  (たとえば検査の 28k/s は、数分間の溜まりのはき出しのあいだの最大。全部の段を同時に動かすと検査は 11〜16k/s で、毎秒 2 万件を保ち続けた実行は無い)。

## 動かす(手元の Docker)

要るもの: 動かすには Docker(compose v2)、bash、Python 3。試験を回すには Python 3.12 と [uv](https://docs.astral.sh/uv/)、Java 17 と Maven、Node 22。
Rust は、データの生成器を直接動かすとき(下)だけ要る。`ci/stack_up.sh` はコンテナの中で組み立てて動かす。

```bash
ci/stack_up.sh
```
全部の部品を起こし、試験データの量(加入者 約7,000、合計 約10万件、正解つきのインシデント5件)を作って受け口と
Kafka に流し、検知が落ち着くまで待つ(10〜15分)。鍵は `.secrets/` に作られる(`deploy/secrets.sh`)。利用者とパスワードは、
`seed` のジョブが `.secrets/demo-users.json` に書く。

- クラウドの開発用のコンテナ(外への HTTPS が中継を通る所)では、先に `dev/images.sh` を流す。元のイメージに中継の証明書を足し、
  イメージのビルドが依存を取れるようにする。ふつうの機械では `ci/stack_up.sh` だけでよい。
- 画面: http://localhost:8080 。`.secrets/demo-users.json` の利用者 ID とパスワードで入る(役割ごとの見本の利用者)。
- copilot に LLM を使うときは、起こす前に `OPENAI_API_KEY` を渡す(無ければ縮退モードで答える)。モデルはエージェントごと: 加入者の案件(請求の問い合わせ)は `INQUIRY_AGENT_MODEL`(空なら gpt-6-luna)、インシデント(収益保証)と答え直しは `RA_AGENT_MODEL`(空なら gpt-6.1-sol)。`services/src/racopilot/copilot/agents.py`、ADR 0013。
- 止める: `docker compose -f deploy/compose.yaml down`(データも消すなら `-v`)。

## 試験

```bash
python3 ci/gates.py --only functional
```
```bash
python3 ci/gates.py --only security
```
```bash
python3 ci/gates.py --only ai_quality
```
- functional: 全部の単体と結合の試験(Java、Python、画面)と、生成したデータを取り込みと検査に通す e2e。試験用の
  PostgreSQL・ClickHouse(`dev/up.sh`)と、e2e のデータ(`.work/ci-data`)は、無ければ自分で用意する。
- security: 静的解析、依存と秘密の検査、漏れの試験、権限の否定テスト。
- ai_quality: 動いている環境(上の `ci/stack_up.sh`)に対して、検知を正解の表と突き合わせ(`ci/truth_check.py`)、copilot を
  正解つきの集合で評価し(`racopilot.evalset`。LLM の鍵が要る。検知の層だけなら `--detector-only` で LLM を呼ばずに測れる)、3つの出口に平文が出ていないかを見回る(`ci/leak_sweep.sh`)。
- 記録は `.work/ci/<実行ID>/`(git には入れない)。

### 負荷・障害・訓練の試験

動いている環境(手元の compose か Azure の VM)に対して手で流した。やり方は `evidence/` の各記録(`load/`、`failures/`、`drills/`、
`detection/`)に書いてある。リポジトリには使った道具があるが、試験ごとに1本のスクリプトにはなっていない:
- `python -m opsim.inject`(`simulator/` で): 流し続けの送り手に障害(料金の誤り、記録の欠落、重複、相手先の抜け、不正)を起こし、見つかるまでの時間を出す。
- `ci/copilot_probe.py`: 動いている copilot にサンプルの問いを投げ、答えの時間と状態を出す。
- `dev/compose.bench.yaml`: 受ける側(Kafka、取り込み、検査)を手元で起こし、処理量を測る。
- `evidence/disputes/2026-12-16-triage_measure.py` と `evidence/copilot/2026-12-16-route_latency.sql`: その2つの記録の測り方。

## データを作り直す

```bash
cd simulator && uv run python -m opsim.generate --seed 7 --peak-rate 0.1
```
初めて流すとき、Rust の送り手(`simulator/engine`)を cargo で組み立てる。同じ種からは同じバイト列ができる。量は `--scale`(加入者と苦情の倍率)と `--peak-rate`(週でいちばん多い時間の毎秒の件数)。
`--peak-rate 0.1` は試験の量(合計 約10万件。`ci/stack_up.sh` の既定)で、`evidence/` と `screenshots/` の試験・評価・訓練・画面の写しは、記録に別に書いていなければこの量を使った。
`--peak-rate` を付けないと生成器の既定の 50 になり、大きな量の版(利用記録 約3,500万件。`simulator/README.md`)になる。
元データは `data/raw`(bitext、telco-churn)と、集計済みのミラノの動き `data/derived/milano_pattern.json`。

## リリースの流れ

- 毎日の作業は `develop` に取り込む。`main` に入るのは、`develop` から切った `release/<日時>` の枝の PR だけ。
- PR では GitHub Actions(`.github/workflows/release-gates.yml`)が3つの関門を回す。全部通ったものだけを取り込むのは従っている決まりで、GitHub が強制してはいない(このプランでは枝の保護が無い。`docs/release-notes.md` の 6章)。
- `main` に入ったものは staging(Azure の VM)に載る(`.github/workflows/deploy-staging.yml` → `deploy/azure/deploy.sh`)。

## 課題文の項目から広げたところ

詳しい形は `docs/contracts.md`(事業者側が出すもの 4章、マスク済みの記録 5章)と `docs/api.md`。

- **利用記録**: 課題文の項目(`msisdn`、`service`、`start_time`、`duration_or_volume`、`cell_id`、`tariff_id`、`rated_amount`、
  `gt_incident_id`)に、`record_id`(重複を除く鍵)、`imsi`、`imei`、`rating_group`(料金の区分。単位もこれで決まる)、
  `partner_id`(ローミングの相手先)を足した。`duration_or_volume` は `quantity`(単位は `rating_group` ごと)にした。
  届き方は、仲介の装置ごとのファイル(CSV と固定長の2つの書式)で、先頭と末尾の行に装置・連番・件数を持つ(連番の抜けと件数の
  差を検査するため)。空の `rated_amount` は未課金。`gt_incident_id` は評価だけが使い、取り込みで切り離す。
- **チャージ**: 課題文の項目のまま(`recharge_id`、`msisdn`、`channel`、`amount`、`balance_before`、`balance_after`、`timestamp`)。
- **是正(監査)**: 課題文の項目に、`kind`(補償、料金の巻き戻し、精算の保留)、根拠(`evidence`)、戻し方(`rollback_plan`)、
  承認ごとの役割と時刻、対象ごとの状態、突き合わせの結果、取り消しを足した。状態に `failed`(課金システムが断り、何も
  実行されなかった)を足した。
- **ほかに作るもの**: 相手先の精算ファイル、仲介・課金システムのログ、加入者の台帳、参照表(番号帯、セル、網の装置)、
  苦情(文とメール)、料金表の文書(PDF)、課金システムの代役の初期状態、正解の表と、仕込んだ平文の値の一覧。
