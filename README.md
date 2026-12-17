# Revenue Assurance Copilot (prepaid billing revenue assurance)

_Japanese version below: [日本語](#japanese)_

A prototype that detects under-charging and over-charging in a telecom operator's prepaid billing from the records it receives, groups them into incidents, shows cause and impact,
answers RA analysts' questions with evidence, and carries out credits and tariff rollbacks through an approval flow. The brief is
`references/AI-Powered_Telecom_Prepaid_Billing_and_Revenue_Assurance_Copilot.pdf`.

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

## Run it (local Docker)

Requirements: Docker (compose v2), Python 3.12 and [uv](https://docs.astral.sh/uv/), Java 17 and Maven, Node 22, Rust (data generation).

```bash
ci/stack_up.sh
```
Starts all components, generates data at the volume the brief suggests (about 7,000 subscribers, about 100,000 records in total, 5 incidents with ground truth), sends it to the intake and
Kafka, and waits until detection settles (10–15 minutes). Keys and passwords are created in `.secrets/` (`deploy/secrets.sh`).

- Screens: http://localhost:8080 . Users and passwords are in `.secrets/demo-users.json` (sample users per role).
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

## Regenerate the data

```bash
cd simulator && uv run python -m opsim.generate --seed 7
```
The same seed produces the same bytes. Volume is set by `--scale` (multiplier for subscribers and complaints) and `--peak-rate` (records per second in the busiest hour of the week).
Source data is `data/raw` (bitext, telco-churn) and the aggregated Milan pattern `data/derived/milano_pattern.json`.

## Release flow

- Daily work is merged into `develop`. Only PRs from `release/<datetime>` branches cut from `develop` go into `main`.
- On a PR, GitHub Actions (`.github/workflows/release-gates.yml`) runs the three gates, and only changes that pass all of them are merged.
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

## 動かす(手元の Docker)

要るもの: Docker(compose v2)、Python 3.12 と [uv](https://docs.astral.sh/uv/)、Java 17 と Maven、Node 22、Rust(データの生成)。

```bash
ci/stack_up.sh
```
全部の部品を起こし、課題文の目安の量のデータ(加入者 約7,000、合計 約10万件、正解つきのインシデント5件)を作って受け口と
Kafka に流し、検知が落ち着くまで待つ(10〜15分)。鍵とパスワードは `.secrets/` に作られる(`deploy/secrets.sh`)。

- 画面: http://localhost:8080 。利用者とパスワードは `.secrets/demo-users.json`(役割ごとの見本の利用者)。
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

## データを作り直す

```bash
cd simulator && uv run python -m opsim.generate --seed 7
```
同じ種からは同じバイト列ができる。量は `--scale`(加入者と苦情の倍率)と `--peak-rate`(週でいちばん多い時間の毎秒の件数)。
元データは `data/raw`(bitext、telco-churn)と、集計済みのミラノの動き `data/derived/milano_pattern.json`。

## リリースの流れ

- 毎日の作業は `develop` に取り込む。`main` に入るのは、`develop` から切った `release/<日時>` の枝の PR だけ。
- PR では GitHub Actions(`.github/workflows/release-gates.yml`)が3つの関門を回し、全部通ったものだけを取り込む。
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
