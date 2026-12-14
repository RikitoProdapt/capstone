# pipeline

Flink 2.3(DataStream API、Java 17)のジョブ2つ。取り決めは `docs/contracts.md` が正。

| ジョブ | 動かす場所 | 入力 | 出力 |
|---|---|---|---|
| `intake` | clear zone | `op.usage.csv` `op.usage.fw` `op.recharge` `op.log` `op.settlement`(平文) | `ra.usage` `ra.recharge` `ra.file` `ra.log` `ra.settlement` `ra.reject` `eval.label` |
| `checks` | マスク済みの側 | `ra.usage` `ra.recharge` `ra.file` `ra.log` `ra.settlement` `ra.reject` `ra.tariff` | `ra.finding` `ra.alarm` |

## 構成

```
pipeline/
  common/    トピック名、JSON、Kafka の読み書き、実行環境の設定(チェックポイントなど)。平文は扱わない
  masking/   マスク(取り決め 3章)。Masker、RefTables。Flink に依存しない
  intake/    行の解析(CSV、固定長、JSON、ログ)→ マスク → ra.*。common と masking に依存
  checks/    到着時の検査 → finding、アラーム。common だけに依存(masking にも鍵にも依存しない)
  local/     LocalRunner。両方のジョブを1つの JVM に埋め込んで起動する
  run-local.sh
```

`checks` が `masking` を参照していないことは、Maven の依存と `RatingTest.checksDoesNotSeeTheMaskingModuleOrLabels` で確かめている。
`checks` は `eval.label` を読まず、`gt_incident_id` を持つ型もない。

純粋な処理(`Masker`、`UsageParsers`、`LogLineParser`、`IntakeProcessor`、`Rating`)は Flink なしで単体テストできる。

## ビルド、テスト、実行

```bash
cd pipeline
../.tools/apache-maven-3.9.16/bin/mvn -q test       # 全テスト(58件)
../.tools/apache-maven-3.9.16/bin/mvn -q package    # jar を作る
```

- クラスタに投入する jar: `intake/target/intake-0.1.0-job.jar`(入口 `racopilot.pipeline.intake.IntakeJob`)、
  `checks/target/checks-0.1.0-job.jar`(入口 `racopilot.pipeline.checks.ChecksJob`)。Flink 本体は含めない。Kafka コネクタと Jackson は含む。
- この PC で動かす: `MASK_KEY_FILE=... ./run-local.sh`(`--build` で作り直す)。web UI は起動しない。Ctrl+C で止める。

環境変数:

| 名前 | 既定 | 使うジョブ |
|---|---|---|
| `KAFKA_BOOTSTRAP` | `localhost:9092` | 両方 |
| `MASK_KEY_FILE` | (必須) | intake だけ |
| `REF_DIR` | `data/landing/ref` | intake だけ |
| `PIPELINE_PARALLELISM` | 1 | 両方 |
| `CHECKPOINT_DIR` | `data/runtime/flink/checkpoints` | 両方(ジョブ名のサブディレクトリを切る) |
| `CHECKPOINT_INTERVAL_MS` | 10000 | 両方 |
| `STATE_BACKEND` | `rocksdb` | 両方(`hashmap` も可) |
| `KAFKA_TRANSACTION_TIMEOUT_MS` | 900000 | 両方 |
| `RESTORE_PATH` / `INTAKE_RESTORE_PATH` / `CHECKS_RESTORE_PATH` | なし | 再開に使うチェックポイント |
| `CHECKS_RETENTION_HOURS` | 168 | checks。加入者・装置ごとの状態を残す長さ(加入者ごとの状態は「届いた時刻」で測る。下の「状態と規模」) |
| `CHECKS_SOURCE_IDLE_SECONDS` | 60 | checks。この秒数のあいだ記録の無いパーティションを、入力の進み具合の計算から外す(状態の掃除を止めないため。検知には関係しない) |
| `CHECKS_SETTLEMENT_TTL_DAYS` `CHECKS_ALARM_TTL_DAYS` `CHECKS_REJECT_TTL_DAYS` | 45 / 30 / 7 | checks。実時間の TTL |
| `INTAKE_FILE_CONTEXT_TTL_HOURS` | 168 | intake。末尾行の来ないファイルの文脈を消すまで |
| `LOCAL_JOBS` | `intake,checks` | LocalRunner。片方だけ動かすとき |

鍵と参照表は、ジョブの定義には入れず、処理役(TaskManager)が起動時にファイルから読む。コンテナでは処理役に同じパスで見せること。

## 届け方の保証

- チェックポイントは exactly-once。Kafka の読み取り位置は Flink の状態に入り、チェックポイントの完了時に Kafka にも記録する。
- 書き込みは Kafka のトランザクション(`DeliveryGuarantee.EXACTLY_ONCE`)。チェックポイントが完了したときに確定するので、下流から見える遅れはチェックポイント間隔ぶんある。読む側は `read_committed`(checks もそうしている)。
- 止めてもチェックポイントは残す(`RETAIN_ON_CANCELLATION`)。LocalRunner は起動時に最も新しいチェックポイントを探して続きから始める。クラスタでは `RESTORE_PATH` か `flink run -s` で渡す。
- それとは別に、事業者が同じ記録を送り直した場合は、`record_id` / `recharge_id` / ファイル名 / 行番号で再送として捨てる(アラームにしない)。

## intake の振る舞い

- 利用と精算は「トピック + Kafka のキー」で分け、先頭行(`#HDR` / `H`)の内容をキーごとの状態に持って、後続の行に `ne_token` `source_file` `file_seq` を付ける。末尾行で `ra.file` の TRAILER(宣言した件数と届いた件数)を出して状態を消す。
- 届いた件数は、解釈できなかったデータ行も数える(退けた行は `PARSE_REJECT` で別に分かる)。
- 先頭行が無いままデータ行が届いた場合、記録は捨てずに `ne_token` と `file_seq` を null で出す。
- 解釈できない行は `ra.reject` に理由のコードだけを出す。行の中身は出さない。例外(`RejectException`)は理由のコードしか持たず、スタックトレースも作らない。
- マスクしないで通す項目(`record_id` `tariff_id` `rating_group` `partner_id` ファイル名など)は形を検証し、合わなければ行ごと退ける。最後に、出そうとしている記録にその行の平文(電話番号、IMSI、IMEI、セル ID、ホスト名、IP)が残っていないかを確かめ、残っていれば `LEAK_GUARD` で退ける。
- ログ: `key=value` を分解し、秘密の鍵(`api_key` `password` `secret` `token` `authorization` を名前に含むもの)は `[REMOVED]`、`host` / `ip` はトークン、`file` と `record` は形が合えばそのまま、ほかの値と本文は自由文の規則で消し込む。`key=value` でも `msg` でもない断片(`Authorization: Bearer …` など)は本文の前に付けて同じ規則を通す。
- `gt_incident_id` は `eval.label` にだけ出す(値があるときだけ)。

## checks の振る舞い

すべての判定は記録が届いたときに行う。タイマー、一定間隔の処理、しきい値は使っていない。

| control | キー | 判定 |
|---|---|---|
| `UNRATED_USAGE` `RATING_MISMATCH` `INVALID_ZERO_RATING` `DUPLICATE_CHARGE` | `sub_token` | 料金表(ブロードキャスト状態)から `ceil(quantity/unit_size)*price_per_unit` を計算し、BigDecimal で比べる。版は `start_time` の時点で有効なもの。`delta = 実際 − 本来`(正は取りすぎ) |
| `RECHARGE_ARITHMETIC` `BALANCE_CONTINUITY` | `sub_token` | `delta = 本来の残高 − 実際の残高`(残高が少なければ取りすぎで正) |
| `FILE_SEQUENCE_GAP` `FILE_COUNT_MISMATCH` | 流れ + 装置(または相手) | 連番の飛び、宣言した件数と届いた件数 |
| `MEDIATION_IN_OUT_DIFF` | `ne_token` | `FILE_CLOSE` の `records_in ≠ records_out` |
| `SETTLEMENT_MISMATCH` | 相手・日・サービス・rating_group | こちらの件数と金額(再送を除いた利用の合計)と精算の行。`delta = こちら − 相手` |
| `PARSE_REJECT` | ファイル | `ra.reject` の1行。checks が読めなかった `ra.*` の記録も、位置だけを載せてこれにする |

**訂正と解消**: 同じ対象の finding は同じ `finding_id`(control と対象の ID のハッシュ)で出し直す。`detail.status` が `open` / `revised` / `resolved`。アラームは、訂正なら金額を差し替え、解消なら件数と金額を引く。件数が 0 になれば `status: cleared`。

**料金表より先に届いた利用**: 料金表に `tariff_id` が無い(またはその時刻に有効な版が無い)利用は、取り決めどおりすぐ `UNRATED_USAGE` として出し、記録を状態に持っておく。料金表が届いたら判定し直し、正しければ解消、違っていれば `UNRATED_USAGE` を解消して `RATING_MISMATCH` などを出す。黙って落とすことも、黙って待つこともしない。起動直後に料金表より先に利用を読むと、いったん出て解消される finding が出る。

**残高のつながり**: チャージ R の直前のチャージを P として `P.balance_after − Σ(P.ts, R.ts] の rated_amount = R.balance_before` を確かめる。利用やチャージが時刻の順に届かなくても、届いたときにその区間を判定し直す(遅れた利用が届けば訂正か解消になる)。その加入者で最初に見たチャージには、比べる相手が無いので判定しない。

**アラーム**: `alarm_id` = control + 軸 + 1時間の区切り(出来事の時刻)のハッシュ。軸は control ごとに、原因の場所を表す項目だけ(利用系: service、rating_group、tariff_id、ne_token、circle、cell_cluster、partner_id。チャージ系: circle、channel。ファイル系: ne_token / partner_id、stream)。finding が1件届くたびに出し直す。`subscribers` は HyperLogLog(レジスタ 1024 個)の概数。

## 状態と規模

| 状態 | キー | 増え方 | 消し方 |
|---|---|---|---|
| 見た ID(再送の確認) | 加入者 | 加入者 × 保持期間の記録数 | 届いた時刻で(入力全体の進み具合 − 保持期間 より前に届いたものを、記録が届いたときに消す) |
| 重複課金の指紋(最初の記録そのもの) | 加入者 | 同上 | 同上 |
| 料金表を待つ利用 | 加入者 | 料金表に無い tariff_id の利用だけ | 料金表が届いたとき。または同上 |
| 残高の台帳(チャージと、その後の課金) | 加入者 | チャージ数 + 保持期間の課金 | 保持期間より前に届いた課金は、直前のチャージに合計として畳む。チャージは基準の1件を残す。最近届いた記録より後の時刻のものは畳まない |
| 料金表 | ブロードキャスト | タリフ × 版(小さい) | 消さない |
| 連番、開いている抜け、見たファイル | 流れ + 装置 | 装置数 × 保持期間のファイル数 | そのキーに届いた時刻(`arrived_at`)で |
| 精算の合計 | 相手・日・サービス・rating_group | 小さい | 実時間の TTL(日が過ぎると次の記録が来ないため) |
| アラーム | alarm_id | 場所 × 時間帯 | 実時間の TTL(同上) |
| 退けた行の確認 | ファイル | 退けた行の数 | 実時間の TTL(同上) |

- 5,000万加入者で大きくなるのは加入者ごとの状態。1件あたり数十バイトの項目が「加入者 × 保持期間の記録数」だけ並ぶ。保持期間 7日、1日 20件なら加入者あたり約 140件 × 3種で、合計は約 200億項目、1 TB 前後の規模になる(概算。実測はしていない)。メモリには載らないので、コンテナでは RocksDB(増分チェックポイント)を使い、並列度を上げて分ける。キーは `sub_token` なので偏りは小さい。保持期間は `CHECKS_RETENTION_HOURS` で縮められる。
- **保持期間の測り方**: 加入者ごとの状態は、記録が書いている時刻(`start_time` など)ではなく「届いた時刻」(Kafka が `ra.*` の記録に付けた時刻)で測る。基準は Flink のウォーターマークで、読んでいる全パーティションのうち、届いた時刻で最も遅れているものを表す。演算子は記録が届いたときにその値を読むだけで、タイマーは使わない。止まっていたあとに何日分もまとめて読むと、トピックやパーティションごとに読む速さが違い、チャージだけが何日も先に進むことがある。記録の時刻で測っていたときは、そこで相手(利用)がまだ読まれていないのに状態を消し、`BALANCE_CONTINUITY` が開いたまま残った(実物の Kafka での 14日分のまとめ読みで 206件)。届いた時刻はパーティションの中で前に戻らないので、まとめ読みの長さや読む順に関係なく、順に届いたときと同じ結果になる。
- **静かなパーティション**: 記録が無いパーティションは進み具合を止めてしまうので、`CHECKS_SOURCE_IDLE_SECONDS` のあいだ記録が無ければ計算から外す(Flink の `withIdleness`。入力側の仕組みで、実時間を使うのはここだけ)。外れても外れなくても検知は止まらない。影響を受けるのは状態を消す時期だけ。全部のパーティションが静かなら、状態は次の記録が届くまで残る。
- **届く順で変わらないようにしてあるもの**: 重複課金は、同じ装置のファイルなら連番(同じファイルなら行番号)の小さいほうを元、大きいほうを重複とする(届いた順では決めない)。連番の抜けは「届いていない番号の続き」ごとに finding 1件で、対象はその続きのすぐ後ろのファイル。
- ファイル・装置・相手をキーにする演算子は量が小さく、並列度 1〜2 で足りる。アラームの足し込みは finding の量に比例する。
- intake の状態は読みかけのファイルの文脈だけ(ファイル数に比例。末尾行で消える)。

## Windows で確かめたこと

- `mvn -q test`: 58件すべて成功(masking 10、intake 16、checks 32)。MiniCluster(並列度 2、チェックポイントあり)と Flink のテスト用の枠で、実物の演算子を動かしている。
- **RocksDB はこの PC では動かなかった**(`librocksdbjni-win64.dll: Can't find dependent libraries`)。テストと LocalRunner は、読めないと分かったら `hashmap` に切り替える。RocksDB での動作は Linux のコンテナで確かめる必要がある(未確認)。
- Kafka の実物(`.tools/kafka_2.13-4.4.0` を別ポートで一時的に起動)に対して `run-local.sh` を動かし、`op.*` に入れた行が `ra.*` に出て、finding 5件とアラーム 5件がトランザクションで確定すること、平文が出力とログに無いこと、止めて起動し直すとチェックポイントから続き、出力が増えないことを確かめた。
- 確かめていないこと: クラスタへの jar の投入、RocksDB、処理の途中(トランザクション未確定)で落としたときの復旧、並列度 2 以上での Kafka 実行、大量データでの性能。

## 分かっている限界

- 保持期間より前に届いた `record_id` がもう一度届くと、新しい記録として検査される(再送として捨てられない)。
- 保持期間より遅れて届いたチャージは、前後の課金を分けられないので、そのチャージと次のチャージの残高のつながりは判定しない(metric `balanceUnverifiable`)。
- チャージが届いてから保持期間のあいだに届かなかった課金は、あとで届いても `BALANCE_CONTINUITY` の判定をやり直さない(finding は開いたまま。metric `balanceLateUsage`)。
- 装置が違う記録どうしの重複課金は、どちらが元かをファイルの連番で決められないので、先に届いたほうを元とする。
- 入力に Kafka の時刻が無いとき(テストで並びを直接渡すとき)は進み具合が無いので、加入者ごとの状態は消えない。
- 料金表の新しい版が、既に検査した利用の時刻までさかのぼって有効になっても、検査済みの利用は判定し直さない(待っている利用だけ判定し直す)。
- `ra.tariff` は `tariff_id` をキーにした圧縮トピックなので、圧縮後は古い版が消える。checks は読んだ版を状態に持つが、状態なしで起動し直すと古い版を知らない。
- 末尾行が来ないファイル(途中で切れたファイル)は、タイマーを使わないので `FILE_COUNT_MISMATCH` にならない。連番の抜けは、次のファイルが届いたときに分かる。
- ファイルの時刻は `ra.file` に `arrived_at` しか無いので、ファイル系の finding の `event_time` は到着時刻。 そのため、まとめ読みではファイル系のアラーム(`FILE_SEQUENCE_GAP`、`FILE_COUNT_MISMATCH`)が、読んだ時刻の1時間にまとまる(14日分で 49件が 1アラーム)。出来事の時刻で分けるには `ra.file` にファイルの作成時刻が要る(取り決めの変更)。
- 精算の行より後に利用が届くと、届くたびに訂正の finding が出る。
- アラームは finding 1件ごとに出し直すので、finding が多い時間帯は `ra.alarm` の書き込みも多い(まとめて出すにはタイマーが要る)。
- 状態の置き場を変えると(rocksdb ⇔ hashmap)、前のチェックポイントからは再開できない。

## 追記: ログの属性と、生成データでの確認

- ログの属性は、種類の決まった鍵(`msisdn` / `*_msisdn`、`imsi`、`imei`、`cell` / `cell_id`、`account` 系)を最初に鍵の名前でトークンにする。`cell` には `attrs.cell_cluster` を足す。同じ値が本文やほかの属性に書かれていれば同じトークンに置き換え、行ごとの最後の確認(平文が残っていれば行を退ける)にもその値を含める。`file` と `record` はそのまま。取り決めは `docs/contracts.md` 5章 `ra.log`。
- `local/src/test/.../GeneratedDataIT` は、`data/generated`(simulator の出力、全14日)を intake と checks に MiniCluster で通し、退けた行が無いこと、`seeded_sensitive.json` の平文が出力に無いこと、control ごとの件数が `ground_truth.json` と `eval.label` に合うことを確かめる。件数は `local/target/generated-data-report.txt` に出る。`data/generated` が無ければ飛ばす。
