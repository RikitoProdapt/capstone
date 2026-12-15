# 構成図

全部のコンポーネント(通信会社の代わりを含む)と、データの通り道。数字は手元(4 コア)で測った実測の値で、測った日と記録は `docs/scaling.md` にある。
コンポーネントや通り道を変えたとき、測り直したときは、この図を直す。

## コンポーネント

| 区分 | 名前 | 何をするか | compose のサービス |
|---|---|---|---|
| Operator side(通信会社の代わり) | Record Sender | 利用記録・チャージ・ログ・精算を作って届ける | `live`(Azure では Container Apps) |
| | OCS Stub | 課金システムの代役(残高、料金設定の版、是正を受ける) | `ocs` |
| Clear zone(番号を隠す前) | File Inbox | 利用記録と精算のファイルを受ける | `sftp` |
| | File Collector | 受けたファイルを1行ずつ Kafka に入れる | `collector` |
| | Raw Queue | 隠す前の記録の列(Kafka の `op.*`) | `kafka` |
| | Masking Ingest | 読み解く・番号を隠す・形を確かめる(Flink) | `intake-jobmanager`、`intake-taskmanager` |
| | Document Ingest | タリフ PDF から料金表、苦情を隠して取り込む | `docintake` |
| | Token Vault | 隠した番号と元の番号の対応 | `vault`、`vault-postgres` |
| | Remediation Executor | 承認された是正を OCS Stub に送る | `executor` |
| Masked zone(隠した後) | Masked Queue | 隠した後の記録の列(Kafka の `ra.*`) | `kafka` |
| | Stream Checks | 二重課金・料金の誤り・残高などを検査する(Flink) | `checks-jobmanager`、`checks-taskmanager` |
| | Store Loader | 記録と検査の結果を Analytics Store と Operational DB に入れる | `loader` |
| | Incident Detector | アラームをインシデントにまとめ、原因と影響を出す | (`loader` の中) |
| | Analytics Store | 記録と検査の結果(ClickHouse) | `clickhouse`、`clickhouse-keeper` |
| | Operational DB | インシデント、承認、監査、台帳、苦情(PostgreSQL) | `postgres` |
| | Document Search | タリフや苦情の文書を探す(Qdrant) | `qdrant` |
| | Trend Aggregator | 程度側の集計を作り直す | `degree-refresh` |
| | API & Copilot | 画面の裏と、問い合わせに答えるエージェント | `api` |
| | Console | 人が見る画面 | `console`(入り口は `caddy`) |

## 図

```mermaid
flowchart LR
  subgraph 送り手側["Operator side(通信会社の代わり。Azure の Container Apps)"]
    送り手["Record Sender<br/>利用記録・チャージ・ログ・精算を作って届ける<br/>毎秒 約124万件まで作れる"]
    課金["OCS Stub<br/>課金システムの代役<br/>残高・料金設定の版"]
  end

  subgraph 受ける側["受ける側の VM(4 コア)"]
    direction LR
    subgraph 平文["Clear zone(番号を隠す前)"]
      受け口["File Inbox<br/>利用記録と精算のファイル<br/>台帳・タリフの文書・苦情"]
      拾い手["File Collector<br/>届いた順に1行ずつ Kafka に入れる<br/>入れたファイルは消す<br/>実測 毎秒 約18万行(1プロセス)"]
      subgraph 平文の列["Raw Queue(Kafka の op.*)"]
        列1["利用記録・精算"]
        列2["チャージ・ログ"]
      end
      subgraph 取り込み["Masking Ingest(Flink)"]
        取管理["管理役<br/>続きから再開するための控え"]
        取処理["処理役<br/>行を読み解く<br/>→ 番号を隠す<br/>→ 形を確かめる(合わない行は退ける)<br/>実測 1コアで 毎秒 約2.8万件"]
      end
      文書["Document Ingest<br/>タリフの文書を料金表に<br/>苦情を隠して取り込む"]
      保管庫["Token Vault<br/>隠した番号と元の番号の対応(暗号化)"]
      実行["Remediation Executor<br/>承認された是正だけを OCS Stub に送る"]
    end

    subgraph 隠した後["Masked zone(隠した後のデータだけ)"]
      subgraph 隠した列["Masked Queue(Kafka の ra.*)"]
        列3["利用記録・チャージ・ファイル<br/>ログ・精算・退けた行・料金表"]
        列4["検査の結果・アラーム"]
      end
      subgraph 検査["Stream Checks(Flink)"]
        検管理["管理役"]
        検処理["処理役 ★最初に詰まる<br/>二重課金・料金の誤り・残高の連続<br/>連番の飛び・件数の差・未課金・精算<br/>実測 1コアで 毎秒 6千〜8千件"]
      end
      入れ手["Store Loader<br/>記録と検査の結果をストアに入れる<br/>入れ終わるたびに Incident Detector を呼ぶ<br/>未測定"]
      検知["Incident Detector<br/>アラームをインシデントにまとめる<br/>原因の順位・影響"]
      倉庫[("Analytics Store(ClickHouse)<br/>記録・検査の結果")]
      関係DB[("Operational DB(PostgreSQL)<br/>インシデント・承認・監査<br/>台帳・苦情")]
      検索[("Document Search(Qdrant)<br/>タリフ・苦情の文書")]
      集計["Trend Aggregator<br/>程度側の集計を作り直す"]
      画面["API & Copilot → Console(HTTPS)<br/>画面の裏と、問い合わせに答えるエージェント"]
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
  倉庫 --> 画面
  関係DB --> 画面
  検索 --> 画面
  画面 -. "隠した文だけ" .-> LLM
  画面 -. "承認された是正" .-> 実行
  実行 -. "元の番号を引く(権限の確認と記録)" .-> 保管庫
  実行 --> 課金
  Kafka注 -.- 平文の列
  Kafka注 -.- 隠した列
```
