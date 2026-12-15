# 構成図

全部のコンポーネント(通信会社の代わりを含む)と、データの通り道。数字は手元(4 コア)で測った実測の値で、測った日と記録は `docs/scaling.md` にある。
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
| | `pii-vault` | 隠した番号と元の番号の対応 | `vault`、`vault-postgres` |
| | `remediation-executor` | 承認された是正(残高の調整、料金設定の巻き戻し、精算の保留)を課金システムに実行する | `executor` |
| Masked zone(隠した後) | `masked-queue` | 隠した後の記録の列(Kafka の `ra.*`) | `kafka` |
| | `revenue-assurance-checks` | 二重課金・料金の誤り・残高・連番の抜け・件数の差・精算などを検査する(Flink) | `checks-jobmanager`、`checks-taskmanager` |
| | `store-loader` | 記録と検査の結果を `analytics-store` と `case-db` に入れ、入れ終わるたびに `incident-builder` を呼ぶ | `loader` |
| | `incident-builder` | アラームをインシデントにまとめ、原因の順位と影響を出す | (`loader` の中) |
| | `analytics-store` | 記録と検査の結果(ClickHouse) | `clickhouse`、`clickhouse-keeper` |
| | `case-db` | インシデント・承認・監査・台帳・苦情(PostgreSQL) | `postgres` |
| | `document-search` | タリフや苦情の文書を探す(Qdrant) | `qdrant` |
| | `baseline-deviation-aggregator` | ふだんとの差を集計する(程度側) | `degree-refresh` |
| | `analyst-api` | 画面の裏の API | `api` |
| | `copilot-agent` | 問い合わせに根拠つきで答えるエージェント(`analyst-api` と同じプロセスで動く) | (`api` の中) |
| | `analyst-console` | 分析担当が見る画面 | `console`(入り口は `caddy`) |

## 図

```mermaid
flowchart LR
  subgraph 送り手側["Operator side(通信会社の代わり。Azure の Container Apps)"]
    送り手["carrier-simulator<br/>利用記録・チャージ・ログ・精算を作って届ける<br/>毎秒 約124万件まで作れる"]
    課金["billing-system-stub<br/>課金システム(OCS)の代役<br/>残高・料金設定の版"]
  end

  subgraph 受ける側["受ける側の VM(8 コア、64GB。Standard_E8s_v5)"]
    direction LR
    subgraph 平文["Clear zone(番号を隠す前)"]
      受け口["file-inbox<br/>利用記録と精算のファイル<br/>台帳・タリフの文書・苦情"]
      拾い手["file-collector<br/>届いた順に1行ずつ Kafka に入れる<br/>入れたファイルは消す<br/>実測 毎秒 約18万行(1プロセス)"]
      subgraph 平文の列["raw-queue(Kafka の op.*)"]
        列1["利用記録・精算"]
        列2["チャージ・ログ"]
      end
      subgraph 取り込み["parse-and-mask(Flink)"]
        取管理["管理役<br/>続きから再開するための控え"]
        取処理["処理役<br/>行を読み解く<br/>→ 番号を隠す<br/>→ 形を確かめる(合わない行は退ける)<br/>実測 1コアで 毎秒 約2.8万件"]
      end
      文書["tariff-complaint-ingest<br/>タリフの文書を料金表に<br/>苦情を隠して取り込む"]
      保管庫["pii-vault<br/>隠した番号と元の番号の対応(暗号化)"]
      実行["remediation-executor<br/>承認された是正だけを billing-system-stub に実行する"]
    end

    subgraph 隠した後["Masked zone(隠した後のデータだけ)"]
      subgraph 隠した列["masked-queue(Kafka の ra.*)"]
        列3["利用記録・チャージ・ファイル<br/>ログ・精算・退けた行・料金表"]
        列4["検査の結果・アラーム"]
      end
      subgraph 検査["revenue-assurance-checks(Flink)"]
        検管理["管理役"]
        検処理["処理役 ★最初に詰まる<br/>二重課金・料金の誤り・残高の連続<br/>連番の飛び・件数の差・未課金・精算<br/>実測 1コアで 毎秒 6千〜8千件"]
      end
      入れ手["store-loader<br/>記録と検査の結果をストアに入れる<br/>入れ終わるたびに incident-builder を呼ぶ<br/>未測定"]
      検知["incident-builder<br/>アラームをインシデントにまとめる<br/>原因の順位・影響"]
      倉庫[("analytics-store(ClickHouse)<br/>記録・検査の結果")]
      関係DB[("case-db(PostgreSQL)<br/>インシデント・承認・監査<br/>台帳・苦情")]
      検索[("document-search(Qdrant)<br/>タリフ・苦情の文書")]
      集計["baseline-deviation-aggregator<br/>ふだんとの差を集計する"]
      API["analyst-api<br/>画面の裏の API"]
      エージェント["copilot-agent<br/>問い合わせに根拠つきで答える(エージェント1体)"]
      画面["analyst-console<br/>分析担当が見る画面(HTTPS)"]
    end
  end

  LLM["LLM(OpenAI)"]
  Kafka注["Kafka(ブローカー1台)<br/>実測 毎秒2.5〜3万件で 0.2〜0.8コア"]

  送り手 -- "ファイル(SFTP)" --> 受け口
  送り手 -- "チャージ・ログ(Kafka)" --> 列2
  受け口 --> 拾い手 --> 列1
  受け口 --> 文書
  列1 --> 取処理
  列2 --> 取処理
  取管理 -.- 取処理
  取処理 --> 列3
  文書 -- 料金表 --> 列3
  文書 --> 関係DB
  文書 --> 検索
  文書 -. 苦情の番号を隠す .-> 保管庫
  列3 --> 検処理
  検管理 -.- 検処理
  検処理 --> 列4
  列3 --> 入れ手
  列4 --> 入れ手
  入れ手 --> 倉庫
  入れ手 --> 検知
  検知 --> 関係DB
  倉庫 --> 集計 --> 倉庫
  倉庫 --> API
  関係DB --> API
  検索 --> エージェント
  倉庫 --> エージェント
  API --> 画面
  API --- エージェント
  エージェント -. "隠した文だけ" .-> LLM
  API -. "承認された是正" .-> 実行
  実行 -. "元の番号を引く(権限の確認と記録)" .-> 保管庫
  実行 --> 課金
  Kafka注 -.- 平文の列
  Kafka注 -.- 隠した列
```
