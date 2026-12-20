# Revenue Assurance Copilot (prepaid billing revenue assurance)

_Japanese version below: [日本語](#japanese)_

A prototype for a prepaid mobile operator's revenue assurance team: it masks subscriber data at intake, detects under- and over-charging, groups alarms into incidents with ranked causes and impact, answers analysts through a copilot, and runs credits and rollbacks only after human approval. Brief: `references/AI-Powered_Telecom_Prepaid_Billing_and_Revenue_Assurance_Copilot.pdf`.

## Summary

- **Release gates**: all three gates passed in the final release run 50229804470 (`640f0a2`, PR #7) and in the earlier release run 50081599766, which was deployed to staging. Each gate blocked an intentional break: functional 50085424765, security 50081843850, AI quality 50102407610 ([gate runs](evidence/ci/2026-12-17-gate-runs.md)). Blocking is by rule (no branch protection on this plan). After the security fixes of 2026-12-20, release candidate `5a112d6` (PR #8, run 50621965015) passed the security gate in CI; the functional checks passed locally; the AI-quality gate was still running when this package was made. The first run on these fixes (50619661525) blocked a real fault.
- **Detection**: true cause ranked first, 5/5 (4 candidate causes) ([detector](evidence/eval/2026-12-16-detector.md)). Impact within ±10% on arrived records, 4/4; unarrived records are shown as an estimate ([impact](evidence/eval/2026-12-17-impact-arrived/README.md)). On the total, 4/5: mediation loss −57% ([detector](evidence/eval/2026-12-16-detector.md)).
- **Copilot** (31 questions, release run): bill explanations 7/7, root cause in top 3 10/10, citations faithful 26/26; 0 seeded clear values in LLM messages, index and logs ([report](evidence/ci/2026-12-17-release-run-50081599766/)).
- **Latency**: billing inquiries P95 6.6 s of LLM time, one user at a time (not measured end to end under load); incident investigation P95 16.4 s (proposed target 30 s). Alarm to incident on the VM: median 108 s, 98.5% within 5 minutes ([record](evidence/detection/2026-12-17-vm-alarm-to-incident.md)).
- **Throughput**: checks ran at 11,000–16,000 records/s with all stages on one 8-core VM; 20,000/s sustained is not met. 50 concurrent copilot users: 0 errors, P95 16.8 s ([load](evidence/load/)).
- **Not built or not met**: fraud and partner agents, fraud patterns, forecasting (design only); seeded vulnerability (pack not received); 11 checks, not 150+ alarm types; no trace from intake to incident. Full list: [release notes §6](docs/release-notes.md).

## Assessment guide

| Where | What it answers |
|---|---|
| [`docs/release-notes.md`](docs/release-notes.md) | Scope, verification, known issues, evidence, risks, exceptions |
| [`docs/architecture.md`](docs/architecture.md) | Architecture, trust boundaries |
| [`docs/adr/README.md`](docs/adr/README.md) | 19 architecture decisions |
| [`docs/nfr.md`](docs/nfr.md) | Result per non-functional requirement |
| [`docs/design-not-built.md`](docs/design-not-built.md) | Design of items not built: Requirement 2, retention, token keys |
| [`docs/scaling.md`](docs/scaling.md) | 20,000 events/s; charging under 50 ms |
| [`docs/capacity-cost.md`](docs/capacity-cost.md) | Capacity and cost |
| [`docs/business-case.md`](docs/business-case.md) | Goals and KPIs |
| [`docs/ai-use.md`](docs/ai-use.md) | Where AI is used and why |
| [`docs/vulnerability-response.md`](docs/vulnerability-response.md) | Seeded vulnerability procedure |
| [`evidence/`](evidence/) | Dated records: `ci/`, `security/`, `eval/`, `copilot/`, `detection/`, `load/`, `failures/`, `drills/`, `leakage/`, `adjustments/`, `disputes/` |
| [`screenshots/`](screenshots/), [`presentation/`](presentation/) | Screens; the 2026-12-17 deck (its 28k/s is a backlog-drain peak) |
| Reference (read only when needed) | [`docs/reference/`](docs/reference/) — API, component contracts, carrier stand-in, workflow sequences; [`console/WORKFLOWS.md`](console/WORKFLOWS.md), [`console/DESIGN.md`](console/DESIGN.md), [`pipeline/README.md`](pipeline/README.md), [`simulator/README.md`](simulator/README.md) |

## Run (local Docker)

Needs Docker (compose v2), bash, Python 3; tests also need Python 3.12 with [uv](https://docs.astral.sh/uv/), Java 17, Maven, Node 22.

```bash
ci/stack_up.sh
```
Starts everything, feeds generated test data and waits for detection (10–15 minutes).

- Screens: http://localhost:8080; users per role in `.secrets/demo-users.json`.
- Copilot LLM: set `OPENAI_API_KEY` first (otherwise degraded mode); models via `INQUIRY_AGENT_MODEL`, `RA_AGENT_MODEL`.
- Stop: `docker compose -f deploy/compose.yaml down` (`-v` deletes data).

## Test

```bash
python3 ci/gates.py --only functional
python3 ci/gates.py --only security
python3 ci/gates.py --only ai_quality
```
`ai_quality` needs the running stack and an LLM key (`--detector-only` skips the LLM). Load, failure and drill tests were run by hand as each `evidence/` record describes (`python -m opsim.inject`, `ci/copilot_probe.py`, `dev/compose.bench.yaml`).

## Regenerate the data

```bash
cd simulator && uv run python -m opsim.generate --seed 7 --peak-rate 0.1
```
Same seed, same bytes. All evidence uses this volume (about 100,000 records) unless stated.

## Release flow

Work merges into `develop`; `release/<datetime>` PRs enter `main` only after the three gates (`.github/workflows/release-gates.yml`) pass.
`main` deploys to the staging VM (`.github/workflows/deploy-staging.yml`).

## Extensions to the brief's fields

Formats: `docs/reference/contracts.md`.

- **Usage records**: added `record_id`, `imsi`, `imei`, `rating_group`, `partner_id`; `duration_or_volume` became `quantity`. Per-device files carry header and trailer counts. Empty `rated_amount` means unrated; `gt_incident_id` is stripped at intake.
- **Recharges**: unchanged.
- **New sources**: settlement, log and reference files, subscriber register, complaints, tariff PDFs, ground truth.
- **Adjustments (audit)**: added `kind`, `evidence`, `rollback_plan`, role and time per approval, status per target, reconciliation, reversal, and status `failed` (refused by the charging system).

## Also in the repository

- `_scratch/`: working notes, not part of the submission; `docs/` is authoritative.
- `evidence/archive/`: superseded records, not relied on.
- `references/`: the brief.
- `CLAUDE.md`, `AGENTS.md` (a copy): instructions for the AI coding assistants; no effect on the system.

---

<a id="japanese"></a>

# Revenue Assurance Copilot(プリペイド課金の収益保証)

プリペイドの通信事業者の収益保証の担当向けの試作。取り込みで加入者のデータをマスクし、取り漏れ・取りすぎを検知し、アラームをインシデントにまとめて原因の順位と影響を示し、copilot で分析担当に答え、補償と巻き戻しは人の承認の後にだけ行う。課題文: `references/AI-Powered_Telecom_Prepaid_Billing_and_Revenue_Assurance_Copilot.pdf`。

## まとめ

- **リリースの関門**: 最終のリリースの実行 50229804470(`640f0a2`、PR #7)と、staging に載せた前のリリースの実行 50081599766 で、3つの関門がすべて通った。どの関門も、わざと壊したものを止めた: 機能 50085424765、セキュリティ 50081843850、AI 品質 50102407610([関門の実行](evidence/ci/2026-12-17-gate-runs.md))。止めるのは決まりによる(このプランには枝の保護が無い)。2026-12-20 のセキュリティの直しの後、リリースの候補 `5a112d6`(PR #8、実行 50621965015)は CI で security の関門を通った。機能の試験は手元で通った。この一式を作った時点で、AI 品質の関門は実行中だった。直しの最初の実行(50619661525)は、本当の不具合を止めた。
- **検知**: 正しい原因が1位、5/5(原因の候補は 4 つ)([検知](evidence/eval/2026-12-16-detector.md))。影響は、届いた記録の分で 4件とも ±10% 以内。届かなかった記録の分は見積もりと示す([影響](evidence/eval/2026-12-17-impact-arrived/README.md))。合計で見ると 4/5 で、仲介の欠落は −57%([検知](evidence/eval/2026-12-16-detector.md))。
- **copilot**(31 問、リリースの実行): 請求の説明 7/7、原因が上位3つ 10/10、引用の忠実さ 26/26。LLM の文、索引、ログに、仕込んだ平文は 0 件([報告](evidence/ci/2026-12-17-release-run-50081599766/))。
- **時間**: 請求の問い合わせは、1人ずつで LLM の時間の P95 6.6 秒(負荷をかけた端から端までは未測定)。インシデントの調査は P95 16.4 秒(提案した目標は 30 秒)。VM でのアラーム → インシデント: 中央値 108 秒、98.5% が 5 分以内([記録](evidence/detection/2026-12-17-vm-alarm-to-incident.md))。
- **処理量**: 8 コアの VM 1台で全部の段を動かすと、検査は毎秒 1.1〜1.6 万件。毎秒 2 万件を保ち続けることは満たしていない。copilot に 50 人が同時: エラー 0、P95 16.8 秒([負荷](evidence/load/))。
- **作っていない・満たしていないもの**: 不正と相手先のエージェント、不正の型、予測(設計だけ)。仕込まれた脆弱性(一式を受け取っていない)。アラームの種類は 150 以上ではなく検査 11 種類。取り込みからインシデントまでの追跡が無い。全部の一覧: [リリースノートの 6章](docs/release-notes.md)。

## 評価の手引き

| 場所 | 答えること |
|---|---|
| [`docs/release-notes.md`](docs/release-notes.md) | 範囲、確かめ方、既知の問題、証拠、リスク、例外 |
| [`docs/architecture.md`](docs/architecture.md) | 構成、信頼の境界 |
| [`docs/adr/README.md`](docs/adr/README.md) | 設計の判断 19 本 |
| [`docs/nfr.md`](docs/nfr.md) | 非機能要件ごとの結果 |
| [`docs/design-not-built.md`](docs/design-not-built.md) | 作っていないものの設計: Requirement 2、保存の期間、トークンの鍵 |
| [`docs/scaling.md`](docs/scaling.md) | 毎秒 2 万件。50 ms 以内の課金判定 |
| [`docs/capacity-cost.md`](docs/capacity-cost.md) | 台数と費用 |
| [`docs/business-case.md`](docs/business-case.md) | 目標と KPI |
| [`docs/ai-use.md`](docs/ai-use.md) | AI を使う所と、その理由 |
| [`docs/vulnerability-response.md`](docs/vulnerability-response.md) | 仕込まれた脆弱性の手順 |
| [`evidence/`](evidence/) | 日付つきの記録: `ci/`、`security/`、`eval/`、`copilot/`、`detection/`、`load/`、`failures/`、`drills/`、`leakage/`、`adjustments/`、`disputes/` |
| [`screenshots/`](screenshots/)、[`presentation/`](presentation/) | 画面の写し。2026-12-17 の発表資料(資料の 28k/s は溜まりのはき出しのあいだの最大) |
| 参照(要るときだけ読む) | [`docs/reference/`](docs/reference/) — API、部品の取り決め、事業者側の代役、業務の流れの順序。[`console/WORKFLOWS.md`](console/WORKFLOWS.md)、[`console/DESIGN.md`](console/DESIGN.md)、[`pipeline/README.md`](pipeline/README.md)、[`simulator/README.md`](simulator/README.md) |

## 動かす(手元の Docker)

要るもの: Docker(compose v2)、bash、Python 3。試験にはさらに Python 3.12 と [uv](https://docs.astral.sh/uv/)、Java 17、Maven、Node 22。

```bash
ci/stack_up.sh
```
全部を起こし、作った試験データを流し、検知を待つ(10〜15分)。

- 画面: http://localhost:8080 。役割ごとの利用者は `.secrets/demo-users.json`。
- copilot の LLM: 先に `OPENAI_API_KEY` を渡す(無ければ縮退モード)。モデルは `INQUIRY_AGENT_MODEL`、`RA_AGENT_MODEL`。
- 止める: `docker compose -f deploy/compose.yaml down`(`-v` でデータも消す)。

## 試験

```bash
python3 ci/gates.py --only functional
python3 ci/gates.py --only security
python3 ci/gates.py --only ai_quality
```
`ai_quality` は動いている環境と LLM の鍵が要る(`--detector-only` なら LLM を呼ばない)。負荷・障害・訓練の試験は、`evidence/` の各記録に書いたやり方で手で流した(`python -m opsim.inject`、`ci/copilot_probe.py`、`dev/compose.bench.yaml`)。

## データを作り直す

```bash
cd simulator && uv run python -m opsim.generate --seed 7 --peak-rate 0.1
```
同じ種からは同じバイト列ができる。証拠は、別に書いていなければこの量(約10万件)を使った。

## リリースの流れ

作業は `develop` に取り込む。`release/<日時>` の PR は、3つの関門(`.github/workflows/release-gates.yml`)が通った後にだけ `main` に入る。
`main` は staging の VM に載る(`.github/workflows/deploy-staging.yml`)。

## 課題文の項目から広げたところ

形は `docs/reference/contracts.md`。

- **利用記録**: `record_id`、`imsi`、`imei`、`rating_group`、`partner_id` を足した。`duration_or_volume` は `quantity` にした。装置ごとのファイルは、先頭と末尾の行に件数を持つ。空の `rated_amount` は未課金。`gt_incident_id` は取り込みで切り離す。
- **チャージ**: そのまま。
- **新しい元**: 精算・ログ・参照表のファイル、加入者の台帳、苦情、料金表の PDF、正解の表。
- **是正(監査)**: `kind`、`evidence`、`rollback_plan`、承認ごとの役割と時刻、対象ごとの状態、突き合わせ、取り消し、状態 `failed`(課金システムが断った)を足した。

## このリポジトリにあるほかのもの

- `_scratch/`: 作業のメモ。提出物ではない。`docs/` を正とする。
- `evidence/archive/`: 置き換わった古い記録。根拠にしない。
- `references/`: 課題文。
- `CLAUDE.md`、`AGENTS.md`(写し): AI のコーディング支援への指示。システムの動きには関わらない。
