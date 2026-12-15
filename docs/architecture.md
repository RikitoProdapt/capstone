# 構成図

全部のコンポーネント(通信会社の代わりを含む)と、データの通り道。数字は実測の代表値(手元の 4 コアか VM で測った値)で、★ はいま最初に詰まる所。測った日と記録は `docs/scaling.md` にある。図ではコンポーネント名を英語にそろえ、動作は英語と日本語で短く書く。
コンポーネントや通り道を変えたとき、測り直したときは、この図を直す。

## コンポーネント

名前は、何をするかが分かるケバブケースにする。名前だけで全部は伝わらないので、この表の「何をするか」と組で使う。

| 区分 | 名前 | 何をするか | compose のサービス |
|---|---|---|---|
| Operator side(通信会社の代わり) | `carrier-simulator` | 通信会社の代わりに、利用記録・チャージ・ログ・精算を作って届ける | `live`(Azure では Container Apps) |
| | `billing-system-stub` | 課金システム(OCS)の代役。残高と料金設定の版を持ち、是正を受ける | `ocs` |
| Clear zone(番号を隠す前) | `file-inbox` | 利用記録と精算のファイルを受ける(SFTP) | `sftp` |
| | `file-collector` | 受けたファイルを1行ずつ Kafka に入れる | `collector` |
| | `raw-queue` | 隠す前の記録の列(Kafka の `op.*`) | `kafka` |
| | `parse-and-mask` | 読み解く・番号を隠す・形を確かめる(Flink) | `intake-jobmanager`、`intake-taskmanager` |
| | `tariff-complaint-ingest` | タリフ PDF から料金表を作り、苦情を隠して取り込む | `docintake` |
| | `pii-vault` | 隠した番号と元の番号の対応 | `vault`、`vault-postgres`(形は `vault-migrate` が当てる) |
| | `remediation-executor` | 承認された是正(残高の調整、料金設定の巻き戻し、精算の保留)と、承認された取り消し(精算の保留を解くを含む)を課金システムに実行する | `executor` |
| Masked zone(隠した後) | `masked-queue` | 隠した後の記録の列(Kafka の `ra.*`) | `kafka` |
| | `revenue-assurance-checks` | 二重課金・料金の誤り・残高・連番の抜け・件数の差・精算などを検査する(Flink) | `checks-jobmanager`、`checks-taskmanager` |
| | `store-loader` | 記録と検査の結果を `analytics-store` と `case-db` に入れ、入れ終わるたびに `incident-builder` を呼ぶ | `loader` |
| | `incident-builder` | アラームをインシデントにまとめ、原因の順位と影響を出す。人がまとめた・分けた決まりを守る | (`loader` の中。人がまとめる・分けるときは `api` の中) |
| | `analytics-store` | 記録と検査の結果(ClickHouse) | `clickhouse`、`clickhouse-keeper` |
| | `case-db` | インシデント・承認・監査・台帳・苦情(PostgreSQL) | `postgres`(形は `migrate` が当てる。`store/postgres/README.md`) |
| | `document-search` | タリフや苦情の文書を探す(Qdrant) | `qdrant` |
| | `baseline-deviation-aggregator` | ふだんとの差を集計する(程度側) | `degree-refresh` |
| | `analyst-api` | 画面の裏の API | `api` |
| | `copilot-agent` | 問い合わせに根拠つきで答えるエージェント(`analyst-api` と同じプロセスで動く) | (`api` の中) |
| | `analyst-console` | 分析担当が見る画面 | `console`(入り口は `caddy`) |
| Observability(進み具合を見る。数字だけで、記録の中身は読まない) | `queue-metrics-exporter` | Kafka の列の末尾の位置と、係(ra-intake、ra-checks、racopilot-loader)が読み終えた位置を数字にする | `kafka-exporter` |
| | `container-metrics` | コンテナごとの CPU とメモリを数字にする | `cadvisor` |
| | `metrics-store` | 上の2つと、部品が自分で数えた数字(Flink の4つは Prometheus reporter のポート 9249 で演算子ごとの件数、`file-collector` と `store-loader`・`incident-builder` はポート 9464 で件数と時間)を 5 秒ごとに取って 14 日残す。clear のネットワークの部品を読むために clear にも入る | `prometheus` |
| | `progress-dashboard` | 取り込みの進み具合の画面(部品ごと・演算子ごとの毎秒の件数、読み残し、書く時間、段ごとの詰まり、チェックポイント、CPU・メモリ)。入り口は `caddy` の `/grafana/`、自前のログイン | `grafana`(ダッシュボードは `deploy/observe/dashboard.py` から作る) |

## 図

```mermaid
flowchart LR
  subgraph op["Operator side / 通信会社の代わり"]
    sim["carrier-simulator<br/>Generates and sends records<br/>記録を作って届ける<br/>1,240,000/s max"]
    ocs["billing-system-stub<br/>Holds balances and tariffs<br/>残高と料金設定を持つ"]
  end

  subgraph vm["VM: 8 cores, 64 GB (Standard_E8s_v5)"]
    direction LR
    subgraph clear["Clear zone / 番号を隠す前"]
      inbox["file-inbox<br/>Receives files (SFTP)<br/>ファイルを受ける"]
      collector["file-collector<br/>Feeds file lines to Kafka<br/>ファイルを Kafka に入れる<br/>180,000/s"]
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
      agent["copilot-agent<br/>Answers with evidence<br/>根拠つきで答える"]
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
  kafka["Kafka: 30,000/s at 0.5 core"]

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
  api --> ui
  agent -. masked text only .-> llm
  api -. approved fixes .-> exec
  exec -. look up numbers .-> vault
  exec --> ocs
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
