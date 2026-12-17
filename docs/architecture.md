# Architecture

_Japanese version below: [日本語](#japanese)_

All components (including the stand-ins for the operator) and the paths data takes. Numbers are throughputs seen on a local 4-core machine or on the VM, and ★ marks the current first bottleneck. The numbers for parse-and-mask, revenue-assurance-checks and store-loader are measurements with dated records in `evidence/load/` (listed in `docs/scaling.md`). The numbers marked "indicative" (carrier-simulator, file-collector, Kafka) were seen during development and have no dated record (`docs/scaling.md`; carrier-simulator in `docs/live-operator.md`). In the diagram, component names are in English, and actions are described briefly (in the Japanese version, in English and Japanese).
Update this diagram whenever components or paths change, or after re-measuring.

## Components

Names are kebab-case and say what the component does. A name alone does not say everything, so use it together with the "What it does" column of this table.

| Zone | Name | What it does | compose service |
|---|---|---|---|
| Operator side (stand-in for the operator) | `carrier-simulator` | Stands in for the operator: creates and delivers usage records, recharges, logs and settlements | `live` (Container Apps on Azure) |
| | `billing-system-stub` | Stub of the online charging system (OCS). Holds balances and tariff configuration versions, and receives remediations | `ocs` |
| | `crm-stub` | Stub of the contact centre CRM (the system of record for complaints). Receives complaint status updates (cause confirmed, credited, cancelled) | `crm` |
| Clear zone (before masking) | `file-inbox` | Receives usage record and settlement files (SFTP) | `sftp` |
| | `file-collector` | Feeds received files into Kafka line by line | `collector` |
| | `raw-queue` | Queue of records before masking (Kafka `op.*`) | `kafka` |
| | `parse-and-mask` | Parses, masks numbers, validates shape (Flink) | `intake-jobmanager`, `intake-taskmanager` |
| | `tariff-complaint-ingest` | Builds tariffs from tariff PDFs, and masks and ingests complaints. Keeps watching the complaint drop location and also ingests complaints newly placed by the continuous sender | `docintake` (one-shot job), `complaint-intake` (watcher) |
| | `pii-vault` | Mapping between masked tokens and original numbers | `vault`, `vault-postgres` (schema applied by `vault-migrate`) |
| | `remediation-executor` | Executes approved remediations (balance adjustment, tariff configuration rollback, settlement hold) and approved reversals (including releasing a settlement hold) on the online charging system. Sends complaint status updates to the CRM | `executor` |
| Masked zone (after masking) | `masked-queue` | Queue of records after masking (Kafka `ra.*`) | `kafka` |
| | `revenue-assurance-checks` | Checks for double charging, tariff errors, balance, sequence gaps, count mismatches, settlement and more (Flink) | `checks-jobmanager`, `checks-taskmanager` |
| | `store-loader` | Writes records and check results to `analytics-store` and `case-db`, and asks `incident-builder` to run each time it finishes writing (PostgreSQL NOTIFY; does not wait). Publishes the count written per file to `ra.loaded` | `loader` |
| | `incident-builder` | Groups alarms into incidents and produces cause ranking and impact. Respects merge and split decisions made by people. One run can take several minutes, so a single instance runs in a process separate from intake | `incident-builder` (inside `api` when a person merges or splits) |
| | `analytics-store` | Records and check results (ClickHouse) | `clickhouse`, `clickhouse-keeper` |
| | `case-db` | Incidents, approvals, audit, register, complaints (PostgreSQL) | `postgres` (schema applied by `migrate`; `store/postgres/README.md`) |
| | `document-search` | Searches tariff and complaint documents (Qdrant) | `qdrant` |
| | `baseline-deviation-aggregator` | Aggregates deviation from the normal baseline (deviation checks) | `degree-refresh` |
| | `analyst-api` | API behind the screens. For the Live screen, reads the masked queue and streams events (`GET /live/stream`) | `api` |
| | `billing-inquiry-agent` | Answers subscriber cases (bill explanations and inquiries) with evidence. Answers with a fast model and re-answers with a strong model if the citation check fails (ADR 0013; same process as `analyst-api`) | (inside `api`) |
| | `revenue-assurance-agent` | Answers incident investigations (cause, impact, actions) with evidence. Strong model (ADR 0013; same process as `analyst-api`) | (inside `api`) |
| | `dispute-triage-agent` | For candidate complaints listed when a cause is confirmed, judges from the text whether each complaint is about that fault. Also adds complaints that arrive after confirmation as candidates (ADR 0012) | `disputes` |
| | `analyst-console` | Screens used by RA analysts | `console` (entry point is `caddy`) |
| Observability (watches progress; numbers only, never reads record contents) | `queue-metrics-exporter` | Turns into metrics the end offsets of Kafka queues and the offsets read by each consumer (ra-intake, ra-checks, racopilot-loader) | `kafka-exporter` |
| | `container-metrics` | Turns CPU and memory per container into metrics | `cadvisor` |
| | `metrics-store` | Scrapes the two above and the metrics components count themselves (the four Flink processes expose per-operator counts through the Prometheus reporter on port 9249; `file-collector`, `store-loader` and `incident-builder` expose counts and timings on port 9464) every 5 seconds and keeps them for 14 days. Also joins the clear network to read clear-network components | `prometheus` |
| | `progress-dashboard` | Intake progress screens (records per second per component and per operator, unread backlog, write time, congestion per stage, checkpoints, CPU and memory). Entry point is `/grafana/` on `caddy`, with its own login | `grafana` (dashboards are built from `deploy/observe/dashboard.py`) |

## Diagram

```mermaid
flowchart LR
  subgraph op["Operator side / stand-ins for the operator"]
    sim["carrier-simulator<br/>Generates and sends records<br/>1,240,000/s max (indicative)"]
    ocs["billing-system-stub<br/>Holds balances and tariffs"]
    crm["crm-stub<br/>Holds complaints"]
  end

  subgraph vm["VM: 8 cores, 64 GB (Standard_E8s_v5)"]
    direction LR
    subgraph clear["Clear zone / before masking"]
      inbox["file-inbox<br/>Receives files (SFTP)"]
      collector["file-collector<br/>Feeds file lines to Kafka<br/>180,000/s (indicative)"]
      raw["raw-queue<br/>Kafka op.*"]
      mask["parse-and-mask<br/>Parses, masks, validates<br/>28,000/s per core"]
      docs["tariff-complaint-ingest<br/>Loads tariffs and complaints"]
      vault["pii-vault<br/>Maps tokens to numbers"]
      exec["remediation-executor<br/>Applies approved fixes"]
    end

    subgraph masked["Masked zone / after masking"]
      mq["masked-queue<br/>Kafka ra.*"]
      checks["revenue-assurance-checks ★<br/>Detects billing anomalies<br/>7,000/s per core"]
      loader["store-loader<br/>Writes results to stores<br/>11,000/s per core"]
      builder["incident-builder<br/>Groups alarms into incidents"]
      ch[("analytics-store<br/>ClickHouse")]
      pg[("case-db<br/>PostgreSQL")]
      qd[("document-search<br/>Qdrant")]
      agg["baseline-deviation-aggregator<br/>Compares with normal"]
      api["analyst-api<br/>Serves the console"]
      dagent["billing-inquiry-agent<br/>Explains a subscriber's bill (fast model)"]
      agent["revenue-assurance-agent<br/>Investigates incidents (strong model)"]
      triage["dispute-triage-agent<br/>Matches complaints to confirmed causes"]
      ui["analyst-console<br/>Screens for analysts"]
    end

    subgraph obs["Observability / watches progress (numbers only)"]
      kexp["queue-metrics-exporter<br/>Queue offsets and lag"]
      cadv["container-metrics<br/>CPU and memory per container"]
      prom[("metrics-store<br/>Prometheus, every 5 s")]
      graf["progress-dashboard<br/>Intake progress screens"]
    end
  end

  llm["LLM (OpenAI)"]
  kafka["Kafka: 30,000/s at 0.5 core (indicative)"]

  sim -- files --> inbox --> collector --> raw
  sim -- recharges, logs --> raw
  inbox --> docs
  raw --> mask --> mq
  mask -. tokens .- vault
  docs -- tariffs --> mq
  docs --> pg
  docs --> qd
  mq --> checks --> mq
  mq --> loader
  loader --> ch
  loader --> builder --> pg
  ch --> agg --> ch
  ch --> api
  pg --> api
  qd --> agent
  ch --> agent
  api --- agent
  qd --> dagent
  ch --> dagent
  api --- dagent
  dagent -. masked text only .-> llm
  api --> ui
  loader -- ra.loaded --> mq
  mq -. live feed .-> api
  agent -. masked text only .-> llm
  api -. approved fixes .-> exec
  api -. unmask one token .-> vault
  exec -. look up numbers .-> vault
  exec --> ocs
  pg -- complaint candidates --> triage
  triage -- judgements --> pg
  triage -. masked text only .-> llm
  exec -- complaint status --> crm
  kafka -.- raw
  kafka -.- mq
  kafka -. offsets .-> kexp
  kexp --> prom
  cadv --> prom
  collector -. counts .-> prom
  mask -. counts per operator .-> prom
  checks -. counts per operator .-> prom
  loader -. counts, write time .-> prom
  prom --> graf
```

## Trust boundaries and where clear data lives

Clear data (numbers, IMSI, devices, names, addresses, ID documents, exact locations, secrets) exists only in the clear zone, in the vault, and on the screens of authorised people.
Each boundary has designated components; no other component crosses it.

| Boundary | What crosses | Protection |
|---|---|---|
| Operator → intake (`file-inbox`, `raw-queue`) | Clear usage records, recharges, logs and settlements; register, complaints, tariffs | The intake is open only inside the VNet (SFTP only for senders with a key). From here on is the clear zone |
| Clear zone → masked zone | Masked records and documents only | Only `parse-and-mask` and `tariff-complaint-ingest` pass data across. Numbers become tokens that keep the operator and region prefix, locations become cell clusters and regions, names become pseudonyms, and ID documents and secrets are removed (`docs/contracts.md` chapter 3). Only `pii-vault` holds the token-to-clear mapping, stored encrypted with AES-GCM |
| Masked zone → external LLM (OpenAI) | Masked questions and tool results | The exit check (`copilot/guard.py`) blocks anything that looks like clear data both before sending and after receiving, and records each block in the audit. Text such as complaints is wrapped as data and not treated as instructions |
| Masked zone → search index (embeddings) | Masked documents only | Only `document` in `case-db` (masked) goes into the index. Fraud investigation notes are documents with restricted access |
| People → screens and API | Masked values within the role and assigned scope | The screens are reachable from the Internet over HTTPS (port 443, terminated by `caddy`); the gate is the application login (user ID and password, argon2 hashes in `case-db`). Permissions are re-read on every request (no permissions from caches or open sessions). Only people with the separate permission `unmask` can restore numbers, and only on screen. Each time is recorded in the audit, and the value is kept in no store |
| Masked zone → `pii-vault` (unmask) | One token per request, and its clear value in the response | Only `analyst-api` calls the vault service (`VAULT_URL`, `POST /unmask`), and only after it has checked the `unmask` permission, the role and assigned scope and a stated reason. It authenticates with a service token; the vault service offers single-token lookup only (`POST /unmask`). Every attempt (allowed, denied, error) is written to the audit; the clear value goes back to the screen only and is not stored (`services/src/racopilot/api/routes.py`, `services/src/racopilot/vault/`) |
| Masked zone → online charging system (remediation) | Approved remediations only | `remediation-executor` (clear zone) turns tokens back into numbers only for remediations with all approvals, and sends them to `billing-system-stub` |
| Masked zone → CRM (complaint status) | Complaint ID, incident ID, confirmed cause and status only | Only complaints that dispute-triage-agent judged to be about that fault are sent, in order from an outbox, by `remediation-executor`. Neither numbers nor complaint text are sent |

That no clear data reaches the three exits (LLM input and output, embeddings and index, logs/traces/errors) is verified by tests (leak tests in `services/tests`,
`IntakeLeakIT` in `pipeline`, e2e) and by sweeps of the running environment (`ci/leak_sweep.sh`; records in `evidence/leakage/`).

### Components attached to both networks

compose has two networks, `clear` and `masked` (`deploy/compose.yaml`). A few components are attached to both, each for one stated reason:

| Component | Why it is on both networks |
|---|---|
| `kafka` | One broker holds both the clear `op.*` and the masked `ra.*` topics. Topics are not separated by permissions (see the target table below) |
| `vault` | The clear zone uses it for masking and remediation; from the masked side only `analyst-api` calls it, with a service token |
| `postgres` (`case-db`) | From the clear side only `tariff-complaint-ingest` (masked documents and complaints) and `remediation-executor` (remediation status, complaint outbox) write to it |
| `qdrant` (`document-search`) | From the clear side `tariff-complaint-ingest` writes the masked text into the index |
| `prometheus` (`metrics-store`) | Reads the counts of the clear-zone components (numbers only) |

### Where clear data exists in this prototype

- In the clear zone: the SFTP landing zone (`file-inbox`, `data/runtime/inbox`), `file-collector`, `raw-queue` (Kafka `op.*`), `parse-and-mask`, `tariff-complaint-ingest`, `remediation-executor`.
- In `pii-vault` (`vault-postgres`, values encrypted with AES-GCM).
- On the VM disk: `data/landing` (tariff PDFs and complaints as delivered) and `data/generated` (the generated records with their clear values, and `ground_truth.json`, which only the evaluation reads). Both are outside git; the SFTP container mounts them.
- On the screens of people with the `unmask` permission, only for the value they restored.

Entry points that are weaker than the production target:

- The Kafka listener for the sender in the VNet (`VNET://<VM private IP>:29092`) is PLAINTEXT without authentication (`deploy/compose.yaml`). Anything inside the VNet can read and write every topic, including clear `op.*`. The SFTP landing zone (key only) and the `billing-system-stub` port are also open inside the VNet only.
- The screens of the measurement VM and of a separate UI-check environment (fixed synthetic data) are public HTTPS endpoints whose gate is the application login (`deploy/azure/README.md`).
- `progress-dashboard` (Grafana) is reachable at `/grafana/` on the same public host. Its gate is a single `admin` login. It shows counts only, no record contents.

## Production target vs. this prototype

This prototype puts one instance of every component on a single VM (plus Container Apps for the sender). The diagram above is the prototype as built. The diagram below is the **production target: design only, not built**.

```mermaid
flowchart LR
  subgraph opnet["Operator network (real systems)"]
    med["Mediation / OCS / partners"]
    crmr["Contact centre CRM"]
  end
  subgraph clearc["Clear zone: separate network and account (TARGET, not built)"]
    sftpt["SFTP landing zone (key only)"]
    kclear["Managed Kafka op.*<br/>TLS + SASL, ACL per zone"]
    maskt["parse-and-mask (Flink, multi-node)"]
    vaultt["pii-vault (HA, backed up)"]
    exect["remediation-executor"]
  end
  subgraph keys["Key management (TARGET)"]
    kv["Key Vault / HSM<br/>token keys, rotation"]
  end
  subgraph maskedc["Masked zone: separate network and account (TARGET, not built)"]
    kmask["Managed Kafka ra.*<br/>TLS + SASL, ACL per zone"]
    checkst["revenue-assurance-checks (Flink, multi-node)"]
    cht[("ClickHouse cluster (replicated)")]
    pgt[("PostgreSQL HA (case-db, audit chain)")]
    apit["analyst-api + agents (several instances)"]
  end
  idp["Corporate identity provider<br/>SSO + MFA"]
  egress["Controlled LLM egress<br/>(no-training contract or in-country model, cost limits)"]
  users["RA analysts, approvers"]

  med -- files --> sftpt --> kclear --> maskt --> kmask
  maskt -. tokens .- vaultt
  kv -. keys .-> vaultt
  kmask --> checkst --> kmask
  kmask --> cht
  kmask --> pgt
  cht --> apit
  pgt --> apit
  users --> idp --> apit
  apit -. masked text only .-> egress
  apit -. unmask one token .-> vaultt
  apit -. approved fixes .-> exect
  exect --> med
  exect --> crmr
```

Differences from the production target:

| | Prototype (now) | Production target (design only; not built) |
|---|---|---|
| Volume | Generated by `carrier-simulator`. Test volume: about 100,000 records in total (seed 7, `--peak-rate 0.1`, the default of `ci/stack_up.sh`), used by the tests, evaluations and drills. Large variant: seed 7 at 50 records/s at peak, about 35 million usage records and 2.1 million recharges (`simulator/README.md`). Load tests on the VM at 20,000 records/s (`docs/scaling.md`, `evidence/load/`) | 1.5 billion records a day, about 20,000/s at peak. Scale each component's instance count (guidelines in `docs/scaling.md`) |
| Deployment | compose on one VM (8 cores). One instance of each component. If the VM is lost, everything stops | Kafka, Flink, ClickHouse and PostgreSQL on multiple nodes, redundant across zones. Clear zone and masked zone on separate networks (and separate accounts) |
| Authentication | Local users and passwords in `case-db` (argon2 hashes); Grafana has its own `admin` login | The operator's corporate identity provider with SSO and MFA. Roles and `unmask` granted from the operator's groups |
| Kafka listener | PLAINTEXT, without authentication, inside the VNet | TLS + SASL, with ACLs per zone (clear producers and `parse-and-mask` only on `op.*`) |
| Backup and disaster recovery | None. Data lives in Docker volumes on the one VM | Scheduled backups and a tested restore for `case-db` (incidents, approvals, the audit hash chain) and for `pii-vault`. Losing the vault means numbers can no longer be restored, so neither unmask nor remediation is possible; the vault and its keys need their own backup and a restore drill. |
| Operator and online charging system | Stubs (`carrier-simulator`, `billing-system-stub`) | Connect to real mediation, online charging system and partners. Rating within 50 ms is on the online charging system side; this prototype runs asynchronously behind charging |
| Token keys | Files (`.secrets/`) | Key management (such as Key Vault HSM), with a key rotation procedure |
| Kafka permissions | `op.*` and `ra.*` are on the same Kafka, not separated by topic permissions | Only the clear zone can read clear `op.*` (separate cluster or topic permissions) |
| Retention period | Prototype rules (`store/analytics/retention.sql`) | Align with the DPDP Act 2023 and the retention rules under the telecom licence (periods to be agreed with the operator) |
| LLM | Calls the OpenAI API directly | A contract under which data is not used for training, or an in-country location. Cost limits and model switching |

---

<a id="japanese"></a>

# 構成図

全部のコンポーネント(通信会社の代わりを含む)と、データの通り道。数字は手元の 4 コアか VM で見た処理量で、★ はいま最初に詰まる所。parse-and-mask、revenue-assurance-checks、store-loader の数字は、`evidence/load/` に日付つきの記録がある実測(`docs/scaling.md` に一覧)。「目安」と付けた数字(carrier-simulator、file-collector、Kafka)は作っている途中に見た値で、日付つきの記録は無い(`docs/scaling.md`。carrier-simulator は `docs/live-operator.md`)。図ではコンポーネント名を英語にそろえ、動作は英語と日本語で短く書く。
コンポーネントや通り道を変えたとき、測り直したときは、この図を直す。

## コンポーネント

名前は、何をするかが分かるケバブケースにする。名前だけで全部は伝わらないので、この表の「何をするか」と組で使う。

| 区分 | 名前 | 何をするか | compose のサービス |
|---|---|---|---|
| Operator side(通信会社の代わり) | `carrier-simulator` | 通信会社の代わりに、利用記録・チャージ・ログ・精算を作って届ける | `live`(Azure では Container Apps) |
| | `billing-system-stub` | 課金システム(OCS)の代役。残高と料金設定の版を持ち、是正を受ける | `ocs` |
| | `crm-stub` | 窓口の CRM(苦情の正本)の代役。苦情の状態の更新(原因の確定・補償済み・取り消し)を受ける | `crm` |
| Clear zone(番号を隠す前) | `file-inbox` | 利用記録と精算のファイルを受ける(SFTP) | `sftp` |
| | `file-collector` | 受けたファイルを1行ずつ Kafka に入れる | `collector` |
| | `raw-queue` | 隠す前の記録の列(Kafka の `op.*`) | `kafka` |
| | `parse-and-mask` | 読み解く・番号を隠す・形を確かめる(Flink) | `intake-jobmanager`、`intake-taskmanager` |
| | `tariff-complaint-ingest` | タリフ PDF から料金表を作り、苦情を隠して取り込む。苦情の置き場は見張り続け、流し続けの送り手が新しく置いた苦情も取り込む | `docintake`(1回流すジョブ)、`complaint-intake`(見張り) |
| | `pii-vault` | 隠した番号と元の番号の対応 | `vault`、`vault-postgres`(形は `vault-migrate` が当てる) |
| | `remediation-executor` | 承認された是正(残高の調整、料金設定の巻き戻し、精算の保留)と、承認された取り消し(精算の保留を解くを含む)を課金システムに実行する。苦情の状態の更新を CRM に送る | `executor` |
| Masked zone(隠した後) | `masked-queue` | 隠した後の記録の列(Kafka の `ra.*`) | `kafka` |
| | `revenue-assurance-checks` | 二重課金・料金の誤り・残高・連番の抜け・件数の差・精算などを検査する(Flink) | `checks-jobmanager`、`checks-taskmanager` |
| | `store-loader` | 記録と検査の結果を `analytics-store` と `case-db` に入れ、入れ終わるたびに `incident-builder` に頼む(PostgreSQL の NOTIFY。待たない)。ファイルごとに入れた件数を `ra.loaded` に出す | `loader` |
| | `incident-builder` | アラームをインシデントにまとめ、原因の順位と影響を出す。人がまとめた・分けた決まりを守る。1 回が数分かかることがあるので、取り込みとは別のプロセスで 1 つだけ動かす | `incident-builder`(人がまとめる・分けるときは `api` の中) |
| | `analytics-store` | 記録と検査の結果(ClickHouse) | `clickhouse`、`clickhouse-keeper` |
| | `case-db` | インシデント・承認・監査・台帳・苦情(PostgreSQL) | `postgres`(形は `migrate` が当てる。`store/postgres/README.md`) |
| | `document-search` | タリフや苦情の文書を探す(Qdrant) | `qdrant` |
| | `baseline-deviation-aggregator` | ふだんとの差を集計する(程度側) | `degree-refresh` |
| | `analyst-api` | 画面の裏の API。ライブの画面には、隠した後の列を読んで出来事を流す(`GET /live/stream`) | `api` |
| | `billing-inquiry-agent` | 加入者の案件(請求の説明と問い合わせ)に根拠つきで答える。速いモデルで答え、引用の確かめに落ちたら強いモデルで答え直す(ADR 0013。`analyst-api` と同じプロセス) | (`api` の中) |
| | `revenue-assurance-agent` | インシデントの調査(原因・影響・打ち手)に根拠つきで答える。強いモデル(ADR 0013。`analyst-api` と同じプロセス) | (`api` の中) |
| | `dispute-triage-agent` | 原因の確定で並んだ候補の苦情を、本文でその障害の苦情か判定する。確定のあとに届いた苦情も候補に足す(ADR 0012) | `disputes` |
| | `analyst-console` | 分析担当が見る画面 | `console`(入り口は `caddy`) |
| Observability(進み具合を見る。数字だけで、記録の中身は読まない) | `queue-metrics-exporter` | Kafka の列の末尾の位置と、係(ra-intake、ra-checks、racopilot-loader)が読み終えた位置を数字にする | `kafka-exporter` |
| | `container-metrics` | コンテナごとの CPU とメモリを数字にする | `cadvisor` |
| | `metrics-store` | 上の2つと、部品が自分で数えた数字(Flink の4つは Prometheus reporter のポート 9249 で演算子ごとの件数、`file-collector` と `store-loader`・`incident-builder` はポート 9464 で件数と時間)を 5 秒ごとに取って 14 日残す。clear のネットワークの部品を読むために clear にも入る | `prometheus` |
| | `progress-dashboard` | 取り込みの進み具合の画面(部品ごと・演算子ごとの毎秒の件数、読み残し、書く時間、段ごとの詰まり、チェックポイント、CPU・メモリ)。入り口は `caddy` の `/grafana/`、自前のログイン | `grafana`(ダッシュボードは `deploy/observe/dashboard.py` から作る) |

## 図

```mermaid
flowchart LR
  subgraph op["Operator side / 通信会社の代わり"]
    sim["carrier-simulator<br/>Generates and sends records<br/>記録を作って届ける<br/>1,240,000/s max(目安)"]
    ocs["billing-system-stub<br/>Holds balances and tariffs<br/>残高と料金設定を持つ"]
    crm["crm-stub<br/>Holds complaints<br/>苦情の正本を持つ"]
  end

  subgraph vm["VM: 8 cores, 64 GB (Standard_E8s_v5)"]
    direction LR
    subgraph clear["Clear zone / 番号を隠す前"]
      inbox["file-inbox<br/>Receives files (SFTP)<br/>ファイルを受ける"]
      collector["file-collector<br/>Feeds file lines to Kafka<br/>ファイルを Kafka に入れる<br/>180,000/s(目安)"]
      raw["raw-queue<br/>Kafka op.*"]
      mask["parse-and-mask<br/>Parses, masks, validates<br/>読み解き・隠し・確かめる<br/>28,000/s per core"]
      docs["tariff-complaint-ingest<br/>Loads tariffs and complaints<br/>料金表と苦情を取り込む"]
      vault["pii-vault<br/>Maps tokens to numbers<br/>隠した番号の対応"]
      exec["remediation-executor<br/>Applies approved fixes<br/>承認された是正を実行"]
    end

    subgraph masked["Masked zone / 隠した後"]
      mq["masked-queue<br/>Kafka ra.*"]
      checks["revenue-assurance-checks ★<br/>Detects billing anomalies<br/>課金の異常を検査する<br/>7,000/s per core"]
      loader["store-loader<br/>Writes results to stores<br/>結果をストアに入れる<br/>11,000/s per core"]
      builder["incident-builder<br/>Groups alarms into incidents<br/>アラームをまとめる"]
      ch[("analytics-store<br/>ClickHouse")]
      pg[("case-db<br/>PostgreSQL")]
      qd[("document-search<br/>Qdrant")]
      agg["baseline-deviation-aggregator<br/>Compares with normal<br/>ふだんとの差を集計"]
      api["analyst-api<br/>Serves the console<br/>画面の裏の API"]
      dagent["billing-inquiry-agent<br/>Explains a subscriber's bill (fast model)<br/>請求を説明する"]
      agent["revenue-assurance-agent<br/>Investigates incidents (strong model)<br/>インシデントを調べる"]
      triage["dispute-triage-agent<br/>Matches complaints to confirmed causes<br/>苦情が障害のものか判定"]
      ui["analyst-console<br/>Screens for analysts<br/>分析担当の画面"]
    end

    subgraph obs["Observability / 進み具合を見る (numbers only)"]
      kexp["queue-metrics-exporter<br/>Queue offsets and lag<br/>列の位置と lag"]
      cadv["container-metrics<br/>CPU and memory per container<br/>コンテナの CPU・メモリ"]
      prom[("metrics-store<br/>Prometheus, every 5 s<br/>5 秒ごとに取る")]
      graf["progress-dashboard<br/>Intake progress screens<br/>進み具合の画面"]
    end
  end

  llm["LLM (OpenAI)"]
  kafka["Kafka: 30,000/s at 0.5 core(目安)"]

  sim -- files --> inbox --> collector --> raw
  sim -- recharges, logs --> raw
  inbox --> docs
  raw --> mask --> mq
  mask -. tokens .- vault
  docs -- tariffs --> mq
  docs --> pg
  docs --> qd
  mq --> checks --> mq
  mq --> loader
  loader --> ch
  loader --> builder --> pg
  ch --> agg --> ch
  ch --> api
  pg --> api
  qd --> agent
  ch --> agent
  api --- agent
  qd --> dagent
  ch --> dagent
  api --- dagent
  dagent -. masked text only .-> llm
  api --> ui
  loader -- ra.loaded --> mq
  mq -. live feed .-> api
  agent -. masked text only .-> llm
  api -. approved fixes .-> exec
  api -. unmask one token .-> vault
  exec -. look up numbers .-> vault
  exec --> ocs
  pg -- complaint candidates --> triage
  triage -- judgements --> pg
  triage -. masked text only .-> llm
  exec -- complaint status --> crm
  kafka -.- raw
  kafka -.- mq
  kafka -. offsets .-> kexp
  kexp --> prom
  cadv --> prom
  collector -. counts .-> prom
  mask -. counts per operator .-> prom
  checks -. counts per operator .-> prom
  loader -. counts, write time .-> prom
  prom --> graf
```

## 信頼の境界と、平文がある場所

平文(番号、IMSI、端末、氏名、住所、身分証、正確な位置、秘密)は、clear zone と保管庫と、権限のある人の画面の上にだけある。
境界ごとに受け持つ部品が決まっていて、ほかの部品はその境界を越えない。

| 境界 | 越えるもの | 守り方 |
|---|---|---|
| 通信会社 → 受け口(`file-inbox`、`raw-queue`) | 平文の利用記録・チャージ・ログ・精算、台帳・苦情・タリフ | 受け口は VNet の中だけに開く(SFTP は鍵のある送り手だけ)。ここから先は clear zone |
| clear zone → masked zone | マスク済みの記録と文書だけ | 渡すのは `parse-and-mask` と `tariff-complaint-ingest` だけ。番号は事業者と地域の頭を残したトークン、位置はセルのまとまりと地域、氏名は仮名、身分証と秘密は消す(`docs/contracts.md` 3章)。トークンと平文の対応は `pii-vault` だけが持ち、AES-GCM で暗号化して保管する |
| masked zone → 外の LLM(OpenAI) | マスク済みの問いとツールの結果 | 出口の検査(`copilot/guard.py`)が、送る前と受けた後の両方で平文らしいものを止め、止めたことを監査に残す。苦情などの文はデータとして包み、指示として扱わない |
| masked zone → 検索の索引(埋め込み) | マスク済みの文書だけ | 索引に入れるのは `case-db` の `document`(マスク済み)。不正調査のメモは閲覧を限った文書にする |
| 人 → 画面・API | 役割と担当の範囲の中の、マスク済みの値 | 画面はインターネットから HTTPS(443 番、`caddy` が終える)で届く。門はアプリのログイン(利用者 ID とパスワード。argon2 のハッシュを `case-db` に置く)。要求ごとに権限を読み直す(キャッシュや開いたセッションの権限は使わない)。番号を元に戻せるのは画面の上で、個別の権限 `unmask` を持つ人だけ。毎回監査に残し、値はどのストアにも残さない |
| masked zone → `pii-vault`(unmask) | 1回の要求に1つのトークンと、その平文の応答 | 保管庫のサービス(`VAULT_URL`、`POST /unmask`)を呼ぶのは `analyst-api` だけで、`unmask` の権限、役割と担当の範囲、理由の記入を確かめてから呼ぶ。サービス用のトークンで入り、保管庫のサービスが出すのは1つずつの引き当てだけ(`POST /unmask`)。試みは毎回(許可・拒否・エラー)監査に残し、平文は画面に返すだけで残さない(`services/src/racopilot/api/routes.py`、`services/src/racopilot/vault/`) |
| masked zone → 課金システム(是正) | 承認された是正だけ | `remediation-executor`(clear zone)が、承認のそろった是正だけをトークンから番号に戻して `billing-system-stub` に送る |
| masked zone → CRM(苦情の状態) | 苦情の ID、インシデントの ID、確定した原因、状態だけ | dispute-triage-agentがその障害の苦情と判定したものだけを、`remediation-executor` が送り箱から順に送る。番号も本文も送らない |

3つの出口(LLM への入力と応答、埋め込みと索引、ログ・追跡・エラー)に平文が出ないことは、試験(`services/tests` の漏れの試験、
`pipeline` の `IntakeLeakIT`、e2e)と、動いている環境の見回り(`ci/leak_sweep.sh`。記録は `evidence/leakage/`)で確かめる。

### 両方のネットワークにつながる部品

compose のネットワークは `clear` と `masked` の2つ(`deploy/compose.yaml`)。両方につながる部品はわずかで、それぞれ理由は1つ:

| 部品 | 両方につながる理由 |
|---|---|
| `kafka` | 1つのブローカーに、平文の `op.*` とマスク済みの `ra.*` の両方を置く。トピックは権限で分けていない(下の目標の表) |
| `vault` | clear zone はマスクと是正に使う。masked 側から呼ぶのは `analyst-api` だけで、サービス用のトークンが要る |
| `postgres`(`case-db`) | clear 側から書くのは `tariff-complaint-ingest`(マスク済みの文書と苦情)と `remediation-executor`(是正の状態、苦情の送り箱)だけ |
| `qdrant`(`document-search`) | clear 側から `tariff-complaint-ingest` がマスク済みの本文を索引に入れる |
| `prometheus`(`metrics-store`) | clear zone の部品の件数を読む(数字だけ) |

### この試作で平文がある場所

- clear zone の中:SFTP の受け口(`file-inbox`、`data/runtime/inbox`)、`file-collector`、`raw-queue`(Kafka の `op.*`)、`parse-and-mask`、`tariff-complaint-ingest`、`remediation-executor`。
- `pii-vault` の中(`vault-postgres`。値は AES-GCM で暗号化)。
- VM のディスク:`data/landing`(届いたままのタリフ PDF と苦情)と `data/generated`(作った記録とその平文の値、評価だけが読む `ground_truth.json`)。どちらも git の外で、SFTP のコンテナがつなぐ。
- `unmask` の権限を持つ人の画面の上(戻した値だけ)。

本番の目標より弱い入り口:

- 送り手のための VNet の中の Kafka の口(`VNET://<VM のプライベート IP>:29092`)は PLAINTEXT で、認証が無い(`deploy/compose.yaml`)。VNet の中からなら、平文の `op.*` を含むどのトピックも読み書きできる。SFTP の受け口(鍵だけ)と `billing-system-stub` の口も、VNet の中だけに開く。
- 計測の VM の画面と、別に置いた画面の確かめ用の環境(固定の合成データ)の画面は、インターネットに開いた HTTPS の口で、門はアプリのログイン(`deploy/azure/README.md`)。
- `progress-dashboard`(Grafana)は、同じ公開の名前の `/grafana/` で届く。門は `admin` 1つのログイン。見えるのは件数だけで、記録の中身は無い。

## 本番の目標と、この試作の違い

この試作は、全部の部品を1台の VM(と送り手の Container Apps)に1つずつ置いたもの。上の図は作ったままの試作。下の図は **本番の目標で、設計だけ。作っていない**。

```mermaid
flowchart LR
  subgraph opnet["Operator network / 本物の仕組み"]
    med["Mediation / OCS / partners<br/>仲介・課金システム・相手先"]
    crmr["Contact centre CRM<br/>窓口の CRM"]
  end
  subgraph clearc["Clear zone: separate network and account (TARGET, not built)<br/>別のネットワークとアカウント(目標。作っていない)"]
    sftpt["SFTP landing zone (key only)<br/>受け口"]
    kclear["Managed Kafka op.*<br/>TLS + SASL, ACL per zone"]
    maskt["parse-and-mask (Flink, multi-node)"]
    vaultt["pii-vault (HA, backed up)<br/>保管庫(冗長・バックアップ)"]
    exect["remediation-executor"]
  end
  subgraph keys["Key management (TARGET) / 鍵の管理(目標)"]
    kv["Key Vault / HSM<br/>token keys, rotation"]
  end
  subgraph maskedc["Masked zone: separate network and account (TARGET, not built)<br/>別のネットワークとアカウント(目標。作っていない)"]
    kmask["Managed Kafka ra.*<br/>TLS + SASL, ACL per zone"]
    checkst["revenue-assurance-checks (Flink, multi-node)"]
    cht[("ClickHouse cluster (replicated)")]
    pgt[("PostgreSQL HA (case-db, audit chain)")]
    apit["analyst-api + agents (several instances)"]
  end
  idp["Corporate identity provider<br/>SSO + MFA / 社の ID 基盤"]
  egress["Controlled LLM egress<br/>(no-training contract or in-country model, cost limits)<br/>管理された LLM への出口"]
  users["RA analysts, approvers<br/>分析担当・承認者"]

  med -- files --> sftpt --> kclear --> maskt --> kmask
  maskt -. tokens .- vaultt
  kv -. keys .-> vaultt
  kmask --> checkst --> kmask
  kmask --> cht
  kmask --> pgt
  cht --> apit
  pgt --> apit
  users --> idp --> apit
  apit -. masked text only .-> egress
  apit -. unmask one token .-> vaultt
  apit -. approved fixes .-> exect
  exect --> med
  exect --> crmr
```

本番の目標と違う所:

| | 試作(いま) | 本番の目標(設計だけ。作っていない) |
|---|---|---|
| 量 | `carrier-simulator` で作る。試験の量: 合計 約10万件(種 7、`--peak-rate 0.1`、`ci/stack_up.sh` の既定)で、試験・評価・訓練に使った。大きな量の版: 種 7、山で毎秒 50 件で、利用記録 約 3,500 万件、チャージ 約 210 万件(`simulator/README.md`)。負荷の試験は VM で毎秒 2 万件(`docs/scaling.md`、`evidence/load/`) | 1日 15 億件、山で毎秒 約 2 万件。部品ごとに台数を増やす(`docs/scaling.md` の目安) |
| 置き方 | 1台の VM(8 コア)に compose。各部品1つ。VM を失うと全部止まる | Kafka・Flink・ClickHouse・PostgreSQL を複数台にし、ゾーンをまたいで冗長にする。clear zone と masked zone を別のネットワーク(と別のアカウント)に分ける |
| 認証 | `case-db` のローカルの利用者とパスワード(argon2 のハッシュ)。Grafana は自前の `admin` のログイン | 通信事業者の社の ID 基盤で SSO と MFA。役割と `unmask` は事業者のグループから与える |
| Kafka の口 | VNet の中で PLAINTEXT、認証なし | TLS + SASL、ゾーンごとの ACL(`op.*` は clear の送り手と `parse-and-mask` だけ) |
| バックアップと災害復旧 | 無い。データは1台の VM の Docker の volume にある | `case-db`(インシデント、承認、監査のハッシュの鎖)と `pii-vault` を定期にバックアップし、戻す手順を試しておく。保管庫を失うと番号に戻せなくなり、unmask も是正もできない。保管庫とその鍵には、専用のバックアップと戻す訓練が要る |
| 通信会社・課金システム | 代役(`carrier-simulator`、`billing-system-stub`) | 本物の仲介・課金システム・相手先とつなぐ。50 ms 以内の課金判定は課金システムの側で、この試作は課金の後ろで非同期に動く |
| トークンの鍵 | ファイル(`.secrets/`) | 鍵の管理(Key Vault の HSM など)。鍵の入れ替えの手順を持つ |
| Kafka の権限 | `op.*` と `ra.*` を同じ Kafka に置き、トピックの権限では分けていない | 平文の `op.*` は clear zone だけが読めるようにする(別のクラスタか、トピックの権限) |
| 保存の期間 | 試作の決まり(`store/analytics/retention.sql`) | DPDP 法 2023 と、通信事業の免許による保存の規則に合わせる(期間は事業者と決める) |
| LLM | OpenAI の API を直接呼ぶ | 契約で学習に使われない形、または国内の置き場。費用の上限と、モデルの切り替え |
