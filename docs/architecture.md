# Architecture

_Japanese version below: [日本語](#japanese)_

The **prototype** as built (one VM) and the **production target** (design only, not built); the last table marks every difference. Prototype throughputs are measured (`docs/scaling.md`). ★ marks the first bottleneck.

## Components

| Zone | Name | Note | compose service |
|---|---|---|---|
| Operator side (stand-ins) | `carrier-simulator` | Stands in for mediation, partners, recharges | `live` (Container Apps on Azure) |
| | `billing-system-stub` | OCS stand-in; receives remediations | `ocs` |
| | `crm-stub` | Receives complaint status | `crm` |
| Clear zone (before masking) | `file-inbox` | Usage and settlement files | `sftp` |
| | `file-collector` | One record per line | `collector` |
| | `raw-queue` | Clear records | `kafka` |
| | `parse-and-mask` | Flink; rules in `docs/reference/contracts.md` ch. 3 | `intake-jobmanager`, `intake-taskmanager` |
| | `tariff-complaint-ingest` | Tariff PDFs, complaints | `docintake` (one-shot), `complaint-intake` (watcher) |
| | `pii-vault` | AES-GCM encrypted | `vault`, `vault-postgres` |
| | `remediation-executor` | Fully approved remediations only | `executor` |
| Masked zone (after masking) | `masked-queue` | Masked records | `kafka` |
| | `revenue-assurance-checks` | Flink; 11 definite checks | `checks-jobmanager`, `checks-taskmanager` |
| | `store-loader` | Per-file counts to `ra.loaded` | `loader` |
| | `incident-builder` | Ranks causes; computes impact | `incident-builder` |
| | `analytics-store` | Records, findings, deviation tables | `clickhouse`, `clickhouse-keeper` |
| | `case-db` | Incidents, approvals, audit, register, complaints | `postgres` |
| | `document-search` | Tariffs, incidents, complaints | `qdrant` |
| | `baseline-deviation-aggregator` | Feeds Deviations | `degree-refresh` |
| | `analyst-api` | Also the Live stream | `api` |
| | `billing-inquiry-agent` | Strong model on citation failure (ADR 0013) | (inside `api`) |
| | `revenue-assurance-agent` | ADR 0013 | (inside `api`) |
| | `dispute-triage-agent` | ADR 0012 | `disputes` |
| | `analyst-console` | HTTPS via Caddy | `console`, `caddy` |
| Observability (numbers only) | `queue-metrics-exporter` | — | `kafka-exporter` |
| | `container-metrics` | — | `cadvisor` |
| | `metrics-store` | Keeps 14 days | `prometheus` |
| | `progress-dashboard` | Grafana at `/grafana/` | `grafana` |

## Prototype architecture (as built)

```mermaid
flowchart LR
  subgraph op["Operator side / stand-ins for the operator"]
    sim["carrier-simulator<br/>Generates and sends records"]
    ocs["billing-system-stub<br/>Holds balances and tariffs"]
    crm["crm-stub<br/>Holds complaints"]
  end

  subgraph vm["VM: 8 cores, 64 GB (Standard_E8s_v5)"]
    direction LR
    subgraph clear["Clear zone / before masking"]
      inbox["file-inbox<br/>Receives files (SFTP)"]
      collector["file-collector<br/>Feeds file lines to Kafka"]
      raw["raw-queue<br/>Kafka op.*"]
      mask["parse-and-mask<br/>Parses, masks, validates<br/>~29,000/s on ~1.05 cores"]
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
  kafka["Kafka"]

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

## Trust boundaries and clear data

Clear data (numbers, IMSI, devices, names, addresses, ID documents, exact locations, secrets) exists only where listed below. Only the named components cross each boundary.

| Boundary | What crosses | Protection |
|---|---|---|
| Operator → `file-inbox`, `raw-queue` | Clear records, register, complaints, tariffs | Open inside the VNet only; SFTP by key |
| Clear → masked zone | Masked records and documents only | Only `parse-and-mask`, `tariff-complaint-ingest`. Rules: `docs/reference/contracts.md` ch. 3 |
| Masked zone → LLM (OpenAI) | Masked questions and tool results | `copilot/guard.py` blocks clear-looking data both ways and audits it; complaint text wrapped as data |
| Masked zone → embeddings index | Masked documents only | Only `document` in `case-db`; fraud notes are access-restricted |
| People → screens, API | Masked values within role and assigned scope | HTTPS; app login (argon2); permissions re-read per request |
| `analyst-api` → `pii-vault` (unmask) | One token; clear value to the screen only | After checking `unmask`, scope and reason; service token; every attempt audited; value never stored |
| Masked zone → OCS (remediation) | Fully approved remediations only | `remediation-executor` resolves tokens |
| Masked zone → CRM | Complaint ID, incident ID, cause, status | `remediation-executor`, matched complaints only; no numbers or text |

Leak tests (`services/tests`, `IntakeLeakIT`, e2e) and live sweeps (`ci/leak_sweep.sh`, `evidence/leakage/`) verify no clear data reaches the LLM, embeddings or logs.

Clear data in this prototype sits in:

- the clear-zone components;
- `pii-vault` (`vault-postgres`, AES-GCM encrypted);
- the VM disk: `data/landing`, `data/generated` (outside git);
- the screen of a person with `unmask`, for the restored value only.

In production: the clear-zone account (landing zone, `op.*` Kafka, `parse-and-mask`, `remediation-executor`, their logs), `pii-vault`, the HSM and the unmask screen.

Five services join both compose networks (`deploy/compose.yaml`): `kafka` (`op.*` and `ra.*`); `vault` (only `analyst-api` calls it from the masked side); `postgres` and `qdrant` (the clear side writes only masked data); `prometheus` (counts only).

## Production target (design only, not built)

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

| | Prototype (now) | Production target (design only) |
|---|---|---|
| Volume | Generated, about 100,000 records (seed 7, `--peak-rate 0.1`); offered 20,000/s on the VM; checks ran at 11,000–16,000/s with all stages running (no sustained 20,000/s run) ([record](../evidence/load/2026-12-16-night-20k.md)) | 1.5 billion a day, 20,000/s peak (`docs/scaling.md`) |
| Deployment | One 8-core VM; losing it stops everything | Multi-node, zone-redundant; zones on separate networks and accounts |
| Authentication | Local users; public HTTPS screens behind the app login; Grafana one `admin` login, password generated on the VM (`.secrets/grafana.password`) | Operator SSO + MFA; roles from operator groups |
| Kafka | One broker, no ACLs; VNet listener PLAINTEXT without auth, so anything in the VNet can read clear `op.*` | TLS + SASL; only the clear zone reads `op.*` |
| Backup and DR | None; Docker volumes on one VM | Tested restore of `case-db` and `pii-vault` with keys (losing the vault ends unmask and remediation) |
| Operator, OCS | Stubs | Real systems; charging (50 ms) stays in the OCS, this system runs behind it |
| Token keys, retention | Key files (`.secrets/`); prototype TTLs (`store/analytics/retention.sql`) | HSM, rotation, periods agreed with legal (`docs/design-not-built.md` §5) |
| LLM | OpenAI API called directly | No-training contract or in-country model; cost limits |

---

<a id="japanese"></a>

# 構成

**試作**(作ったもの。VM 1台)と **本番の目標**(設計だけ。作っていない)。違いはすべて最後の表に示す。試作の処理量は実測(`docs/scaling.md`)。★ は最初に詰まる所。

## コンポーネント

| 区分 | 名前 | 補足 | compose のサービス |
|---|---|---|---|
| Operator side(代役) | `carrier-simulator` | 仲介・相手先・チャージの代役 | `live`(Azure では Container Apps) |
| | `billing-system-stub` | 課金システム(OCS)の代役。是正を受ける | `ocs` |
| | `crm-stub` | 苦情の状態を受ける | `crm` |
| Clear zone(マスク前) | `file-inbox` | 利用記録と精算のファイル | `sftp` |
| | `file-collector` | 1行を1件にする | `collector` |
| | `raw-queue` | 平文の記録 | `kafka` |
| | `parse-and-mask` | Flink。決まりは `docs/reference/contracts.md` 3章 | `intake-jobmanager`、`intake-taskmanager` |
| | `tariff-complaint-ingest` | 料金表の PDF、苦情 | `docintake`(1回だけ)、`complaint-intake`(見張り) |
| | `pii-vault` | AES-GCM で暗号化 | `vault`、`vault-postgres` |
| | `remediation-executor` | 承認のそろった是正だけ | `executor` |
| Masked zone(マスク後) | `masked-queue` | マスク済みの記録 | `kafka` |
| | `revenue-assurance-checks` | Flink。確定側の検査 11 種類 | `checks-jobmanager`、`checks-taskmanager` |
| | `store-loader` | ファイルごとの件数を `ra.loaded` に出す | `loader` |
| | `incident-builder` | 原因を順位づけし、影響を出す | `incident-builder` |
| | `analytics-store` | 記録、finding、程度側の表 | `clickhouse`、`clickhouse-keeper` |
| | `case-db` | インシデント・承認・監査・台帳・苦情 | `postgres` |
| | `document-search` | 料金表、インシデント、苦情 | `qdrant` |
| | `baseline-deviation-aggregator` | Deviations の元 | `degree-refresh` |
| | `analyst-api` | Live の流れも出す | `api` |
| | `billing-inquiry-agent` | 引用に落ちたら強いモデル(ADR 0013) | (`api` の中) |
| | `revenue-assurance-agent` | ADR 0013 | (`api` の中) |
| | `dispute-triage-agent` | ADR 0012 | `disputes` |
| | `analyst-console` | Caddy を通した HTTPS | `console`、`caddy` |
| Observability(数字だけ) | `queue-metrics-exporter` | — | `kafka-exporter` |
| | `container-metrics` | — | `cadvisor` |
| | `metrics-store` | 14 日残す | `prometheus` |
| | `progress-dashboard` | Grafana、`/grafana/` | `grafana` |

## 試作の構成(作ったもの)

```mermaid
flowchart LR
  subgraph op["Operator side / 通信会社の代わり"]
    sim["carrier-simulator<br/>Generates and sends records<br/>記録を作って届ける"]
    ocs["billing-system-stub<br/>Holds balances and tariffs<br/>残高と料金設定を持つ"]
    crm["crm-stub<br/>Holds complaints<br/>苦情の正本を持つ"]
  end

  subgraph vm["VM: 8 cores, 64 GB (Standard_E8s_v5)"]
    direction LR
    subgraph clear["Clear zone / 番号を隠す前"]
      inbox["file-inbox<br/>Receives files (SFTP)<br/>ファイルを受ける"]
      collector["file-collector<br/>Feeds file lines to Kafka<br/>ファイルを Kafka に入れる"]
      raw["raw-queue<br/>Kafka op.*"]
      mask["parse-and-mask<br/>Parses, masks, validates<br/>読み解き・隠し・確かめる<br/>~29,000/s on ~1.05 cores"]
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
  kafka["Kafka"]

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

## 信頼の境界と平文

平文(番号、IMSI、端末、氏名、住所、身分証、正確な位置、秘密)があるのは、下に挙げた場所だけ。各境界を越えるのは、表に書いたコンポーネントだけ。

| 境界 | 越えるもの | 守り方 |
|---|---|---|
| 通信会社 → `file-inbox`、`raw-queue` | 平文の記録、台帳、苦情、タリフ | VNet の中だけに開く。SFTP は鍵で入る |
| clear → masked zone | マスク済みの記録と文書だけ | `parse-and-mask` と `tariff-complaint-ingest` だけ。決まりは `docs/reference/contracts.md` 3章 |
| masked zone → LLM(OpenAI) | マスク済みの問いとツールの結果 | `copilot/guard.py` が行きも帰りも平文らしいものを止め、監査に残す。苦情の本文はデータとして包む |
| masked zone → 埋め込みの索引 | マスク済みの文書だけ | `case-db` の `document` だけ。不正調査のメモは閲覧を限る |
| 人 → 画面・API | 役割と担当の範囲の中の、マスク済みの値 | HTTPS。アプリのログイン(argon2)。権限は要求ごとに読み直す |
| `analyst-api` → `pii-vault`(unmask) | トークン1つ。平文は画面に返すだけ | `unmask`・担当の範囲・理由を確かめてから呼ぶ。サービス用のトークン。試みは毎回監査に残し、値は残さない |
| masked zone → 課金システム(是正) | 承認のそろった是正だけ | `remediation-executor` がトークンを番号に戻す |
| masked zone → CRM | 苦情の ID、インシデントの ID、原因、状態 | `remediation-executor`。結びついた苦情だけ。番号も本文も送らない |

漏れの試験(`services/tests`、`IntakeLeakIT`、e2e)と、動いている環境の見回り(`ci/leak_sweep.sh`、`evidence/leakage/`)で、LLM・埋め込み・ログに平文が出ないことを確かめる。

この試作で平文がある場所:

- clear zone のコンポーネント
- `pii-vault`(`vault-postgres`。AES-GCM で暗号化)
- VM のディスク:`data/landing`、`data/generated`(git の外)
- `unmask` を持つ人の画面(戻した値だけ)

本番では、clear zone のアカウント(受け口、`op.*` の Kafka、`parse-and-mask`、`remediation-executor`、それらのログ)、`pii-vault`、HSM、unmask の画面。

次の5つのサービスは compose の両方のネットワークにつながる(`deploy/compose.yaml`):`kafka`(`op.*` と `ra.*`)、`vault`(masked 側から呼ぶのは `analyst-api` だけ)、`postgres` と `qdrant`(clear 側からはマスク済みのデータだけを書く)、`prometheus`(件数だけ)。

## 本番の目標(設計だけ。作っていない)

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

| | 試作(いま) | 本番の目標(設計だけ) |
|---|---|---|
| 量 | 作ったデータ 約 10 万件(種 7、`--peak-rate 0.1`)。VM に毎秒 2 万件を流し、全段を動かすと検査は毎秒 1.1〜1.6 万件だった(毎秒 2 万件を保ち続けた試験は無い)([記録](../evidence/load/2026-12-16-night-20k.md)) | 1日 15 億件、山で毎秒 2 万件(`docs/scaling.md`) |
| 置き方 | 8 コアの VM 1台。VM を失うと全部止まる | 複数台で、ゾーンをまたいで冗長にする。2つのゾーンを別のネットワークとアカウントに分ける |
| 認証 | ローカルの利用者。公開の HTTPS の画面で、門はアプリのログイン。Grafana は `admin` 1つ。パスワードは VM の上で作る(`.secrets/grafana.password`) | 事業者の SSO と MFA。役割は事業者のグループから |
| Kafka | ブローカー1つで ACL 無し。VNet の口は PLAINTEXT で認証が無く、VNet の中からなら平文の `op.*` を読める | TLS + SASL。`op.*` を読めるのは clear zone だけ |
| バックアップと災害復旧 | 無い。1台の VM の Docker の volume | `case-db` と、`pii-vault` とその鍵を、戻す試験まで済ませる(保管庫を失うと unmask も是正もできない) |
| 通信会社・課金システム | 代役 | 本物の仕組み。課金(50 ms)は課金システムに残り、このシステムはその後ろで動く |
| トークンの鍵、保存の期間 | 鍵はファイル(`.secrets/`)。試作の TTL(`store/analytics/retention.sql`) | HSM、鍵の入れ替え、法務と決めた期間(`docs/design-not-built.md` 5節) |
| LLM | OpenAI の API を直接呼ぶ | 学習に使われない契約か国内のモデル。費用の上限 |
