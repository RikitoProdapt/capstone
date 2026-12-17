# 構成図

全部のコンポーネント(通信会社の代わりを含む)と、データの通り道。数字は実測の代表値(手元の 4 コアか VM で測った値)で、★ はいま最初に詰まる所。測った日と記録は `docs/scaling.md` にある。図ではコンポーネント名を英語にそろえ、動作は英語と日本語で短く書く。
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
    sim["carrier-simulator<br/>Generates and sends records<br/>記録を作って届ける<br/>1,240,000/s max"]
    ocs["billing-system-stub<br/>Holds balances and tariffs<br/>残高と料金設定を持つ"]
    crm["crm-stub<br/>Holds complaints<br/>苦情の正本を持つ"]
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
  qd --> dagent
  ch --> dagent
  api --- dagent
  dagent -. masked text only .-> llm
  api --> ui
  loader -- ra.loaded --> mq
  mq -. live feed .-> api
  agent -. masked text only .-> llm
  api -. approved fixes .-> exec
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
境界を越えるところは、どれも決まった1つの部品が受け持つ。

| 境界 | 越えるもの | 守り方 |
|---|---|---|
| 通信会社 → 受け口(`file-inbox`、`raw-queue`) | 平文の利用記録・チャージ・ログ・精算、台帳・苦情・タリフ | 受け口は VNet の中だけに開く(SFTP は鍵のある送り手だけ)。ここから先は clear zone |
| clear zone → masked zone | マスク済みの記録と文書だけ | 渡すのは `parse-and-mask` と `tariff-complaint-ingest` だけ。番号は事業者と地域の頭を残したトークン、位置はセルのまとまりと地域、氏名は仮名、身分証と秘密は消す(`docs/contracts.md` 3章)。トークンと平文の対応は `pii-vault` だけが持ち、AES-GCM で暗号化して保管する |
| masked zone → 外の LLM(OpenAI) | マスク済みの問いとツールの結果 | 出口の検査(`copilot/guard.py`)が、送る前と受けた後の両方で平文らしいものを止め、止めたことを監査に残す。苦情などの文はデータとして包み、指示として扱わない |
| masked zone → 検索の索引(埋め込み) | マスク済みの文書だけ | 索引に入れるのは `case-db` の `document`(マスク済み)。不正調査のメモは閲覧を限った文書にする |
| 人 → 画面・API | 役割と担当の範囲の中の、マスク済みの値 | 要求ごとに権限を読み直す(キャッシュや開いたセッションの権限は使わない)。番号を元に戻せるのは画面の上で、個別の権限 `unmask` を持つ人だけ。毎回監査に残し、値はどのストアにも残さない |
| masked zone → 課金システム(是正) | 承認された是正だけ | `remediation-executor`(clear zone)が、承認のそろった是正だけをトークンから番号に戻して `billing-system-stub` に送る |
| masked zone → CRM(苦情の状態) | 苦情の ID、インシデントの ID、確定した原因、状態だけ | dispute-triage-agentがその障害の苦情と判定したものだけを、`remediation-executor` が送り箱から順に送る。番号も本文も送らない |

3つの出口(LLM への入力と応答、埋め込みと索引、ログ・追跡・エラー)に平文が出ないことは、試験(`services/tests` の漏れの試験、
`pipeline` の `IntakeLeakIT`、e2e)と、動いている環境の見回り(`ci/leak_sweep.sh`。記録は `evidence/leakage/`)で確かめる。

## 本番の目標と、この試作の違い

この試作は、全部の部品を1台の VM(と送り手の Container Apps)に1つずつ置いたもの。本番の目標と違う所:

| | 試作(いま) | 本番の目標(設計だけ。作っていない) |
|---|---|---|
| 量 | 課題文の目安の量(合計 約10万件)。負荷の試験は VM で毎秒 2 万件(`docs/scaling.md`、`evidence/load/`) | 1日 15 億件、山で毎秒 約 2 万件。部品ごとに台数を増やす(`docs/scaling.md` の目安) |
| 置き方 | 1台の VM に compose。各部品1つ | Kafka・Flink・ClickHouse・PostgreSQL を複数台にし、ゾーンをまたいで冗長にする。clear zone と masked zone を別のネットワーク(と別のアカウント)に分ける |
| 通信会社・課金システム | 代役(`carrier-simulator`、`billing-system-stub`) | 本物の仲介・課金システム・相手先とつなぐ。50 ms 以内の課金判定は課金システムの側で、この試作は課金の後ろで非同期に動く |
| トークンの鍵 | ファイル(`.secrets/`) | 鍵の管理(Key Vault の HSM など)。鍵の入れ替えの手順を持つ |
| Kafka の権限 | `op.*` と `ra.*` を同じ Kafka に置き、トピックの権限では分けていない(`_scratch/to-confirm.md`) | 平文の `op.*` は clear zone だけが読めるようにする(別のクラスタか、トピックの権限) |
| 保存の期間 | 試作の決まり(`store/analytics/retention.sql`) | DPDP 法 2023 と、通信事業の免許による保存の規則に合わせる(`_scratch/to-confirm.md`) |
| LLM | OpenAI の API を直接呼ぶ | 契約で学習に使われない形、または国内の置き場。費用の上限と、モデルの切り替え |
