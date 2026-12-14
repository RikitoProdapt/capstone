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
../.tools/apache-maven-3.9.16/bin/mvn -q test       # 全テスト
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
| `CHECKS_START_FROM` | `earliest` | checks。状態なしで始めるときの読み始め。`earliest` か `committed`(下の「状態なしで始めるとき」) |
| `CHECKS_STATE_TTL_DAYS` | 30 | checks。記録の来なくなった加入者の状態を片付ける実時間の TTL。保持期間の2倍以上(短い値は起動時に断る) |
| `INTAKE_MAX_CLOCK_AHEAD_SECONDS` | 300 | intake。記録の時刻が、届いた時刻よりこれ以上先なら退ける(送り手の時計のずれの許容幅。入力の検証で、検知のしきい値ではない) |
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
- マスクしないで通す項目(`record_id` `recharge_id` `tariff_id` `rating_group` `partner_id` ファイル名など)は形を検証し、合わなければ行ごと退ける。ID とファイル名は「ID の形で、かつ識別子の形でない」ときだけ通す: 7桁以上の数字だけの値(電話番号、IMSI、IMEI)、IP、参照表にあるホスト名やホスト名に見える値、セル ID の形は、ID の欄にあっても通さない(列がずれて別の加入者の番号が `record_id` の位置に来た行は `BAD_RECORD_ID`)。
- **出口の検査**: `ra.*` と `eval.label` に出すすべての記録は、出す直前に JSON 全体を1回たどる。すべての文字列(項目名も)が自由文の規則を通しても変わらないこと(= 識別子や秘密の形が残っていない)、ID の欄が識別子の形でないこと、10桁以上の整数が無いことを確かめ、1つでも外れれば記録ごと `LEAK_GUARD` で退ける。項目ごとの個別の検査ではなく、項目が増えても同じ検査が掛かる。あわせて、その行の平文が残っていないかも確かめる。
- 記録の時刻が届いた時刻より先(許容幅 300 秒)なら `EVENT_TIME_IN_FUTURE` で退ける。先頭行の作成時刻が先のファイルは `BAD_HEADER`。
- ログ: `key=value` を分解し、秘密の鍵(名前のどこかに `api_key` `password` `passwd` `pwd` `secret` `token` `credential` `authorization` を含むもの。`client_secret` `access_token` `db_password` など)は `[REMOVED]`、`host` / `ip` はトークン、名前に `msisdn` `imsi` `imei` `cell` `account` を含む鍵はその種類のトークン、`file` と `record` は ID の形で識別子の形でなければそのまま(そうでなければトークンか `[REMOVED]`)、ほかの値と本文は自由文の規則で消し込む。鍵の名前も同じ規則を通す。
- 自由文の規則(Java 側): `Authorization: <scheme> <値>` と `Bearer` / `Basic` + 長い値、名前に秘密の語を含む `name=値` / `name: 値`、メール、ホスト名(`*.opnet.example` と参照表のもの)、IPv4、セル ID の形(参照表の ID から形を作る。参照表に無いローミング先のセルも形で拾う)、カード番号、前後が英字や `_` でも 10桁以上の数字の並び(`msisdn_9820012345`)。**`services/src/racopilot/masking.py` の自由文の規則はこれより弱い(このタスクでは services/ を変えていない)。同じ入力で Java と Python の結果が違う箇所があるので、Python 側を合わせる必要がある。**`key=value` でも `msg` でもない断片(`Authorization: Bearer …` など)は本文の前に付けて同じ規則を通す。
- `gt_incident_id` は `eval.label` にだけ出す(値があるときだけ)。

## checks の振る舞い

すべての判定は記録が届いたときに行う。タイマー、一定間隔の処理、しきい値は使っていない。

| control | キー | 判定 |
|---|---|---|
| `UNRATED_USAGE` `RATING_MISMATCH` `INVALID_ZERO_RATING` `DUPLICATE_CHARGE` | `sub_token` | 料金表(ブロードキャスト状態)から `ceil(quantity/unit_size)*price_per_unit` を計算し、BigDecimal で比べる。版は `start_time` の時点で有効なもの。`delta = 実際 − 本来`(正は取りすぎ) |
| `RECHARGE_ARITHMETIC` `BALANCE_CONTINUITY` | `sub_token` | `delta = 本来の残高 − 実際の残高`(残高が少なければ取りすぎで正) |
| `FILE_SEQUENCE_GAP` `FILE_COUNT_MISMATCH` | 流れ + 装置(または相手) | 連番の飛び、宣言した件数と届いた件数。連番が最大値(ファイル名の連番の桁数から決める。6桁なら 999999)を越えて 1 に戻るのは続きとして扱い、またいだ抜けも見つける。既に届いた範囲の番号が別のファイルで使われたら、連番の振り直しとして新しい並びを追い直す(metric `sequenceResets`) |
| `MEDIATION_IN_OUT_DIFF` | `ne_token` | `FILE_CLOSE` の `records_in ≠ records_out` |
| `SETTLEMENT_MISMATCH` | 相手・日(その中でサービス・rating_group ごと) | こちらの件数と金額(再送を除いた利用の合計)と精算の行。同じ (サービス, rating_group) の行が複数あれば合計する(同じファイルの同じ `line_no` は再送として足さない)。精算ファイルの末尾行(`ra.file` の TRAILER)が届いたら、行の無かった (サービス, rating_group) を「相手 0件 0円」として比べる(`detail.reason = NO_SETTLEMENT_LINE`)。`delta = こちら − 相手` |
| `PARSE_REJECT` | ファイル | `ra.reject` の1行。checks が読めなかった `ra.*` の記録も、位置だけを載せてこれにする |

**訂正と解消**: 同じ対象の finding は同じ `finding_id`(control と対象の ID のハッシュ)で出し直す。`detail.status` が `open` / `revised` / `resolved`。アラームは、訂正なら金額を差し替え、解消なら件数と金額を引く。件数が 0 になれば `status: cleared`。

**料金表と利用の順序**: 利用は届いたときの料金表で判定し、記録と判定の結果を保持期間のあいだ状態に持つ。料金表の版が届いたら、その版の有効期間に入る利用を全部判定し直し、結果が変わったものだけ同じ `finding_id` で訂正・解消・出し直しをする(解消には `detail.reason = TARIFF_ARRIVED`)。料金表と利用のどちらが先に届いても、新しい版が古い版より先に届いても、最後の結果は同じ。料金表に `tariff_id` が無い利用は、取り決めどおりすぐ `UNRATED_USAGE` として出す(黙って待たない)。

**0円の課金の分け方**(取り決め 5章): `rating_group` が文書の zero-rated の一覧にあれば、料金の行が無くても 0円で正しい。一覧に無いのに 0円なら `INVALID_ZERO_RATING`(料金の行があれば `delta = −本来の金額`、行が無ければ `delta` は null で `detail.reason = ZERO_CHARGE_NO_RATE_FOR_GROUP`)。金額が空、またはタリフが料金表に無い、または行が無いのに 0円でない金額が付いている、は `UNRATED_USAGE`。料金の行の有無で control は変わらない。

**同じ時刻のチャージ**: 同じミリ秒のチャージが複数あるときは、届いた順ではなく `balance_before` の小さい順(同じなら `balance_after`、`recharge_id`)に並べて残高のつながりを確かめる。

**読めない `ra.*` の記録**: `PARSE_REJECT` の出来事の時刻は、その記録が届いた時刻(Kafka の時刻)。処理した時刻は使わないので、読み直しても同じ `alarm_id` になる。

**残高のつながり**: チャージ R の直前のチャージを P として `P.balance_after − Σ(P.ts, R.ts] の rated_amount = R.balance_before` を確かめる。利用やチャージが時刻の順に届かなくても、届いたときにその区間を判定し直す(遅れた利用が届けば訂正か解消になる)。その加入者で最初に見たチャージには、比べる相手が無いので判定しない。

**アラーム**: `alarm_id` = control + 軸 + 1時間の区切り(出来事の時刻)のハッシュ。軸は control ごとに、原因の場所を表す項目だけ(利用系: service、rating_group、tariff_id、ne_token、circle、cell_cluster、partner_id。チャージ系: circle、channel。ファイル系: ne_token / partner_id、stream)。finding が1件届くたびに出し直す。`subscribers` は HyperLogLog(レジスタ 1024 個)の概数。

## 状態と規模

| 状態 | キー | 増え方 | 消し方 |
|---|---|---|---|
| 利用記録と、その料金の判定(再送の確認、重複課金の元、料金表が届いたときの判定し直しに使う) | 加入者 | 加入者 × 保持期間の記録数。1件は記録そのもの(数百バイト) | 届いた時刻で(入力の進み具合 − 保持期間 より前に届いたものを、記録が届いたときに消す)。記録の来なくなった加入者は実時間の TTL |
| 重複課金の指紋(→ 元の record_id)、見たチャージの ID | 加入者 | 同上 | 同上 |
| 残高の台帳(チャージと、その後の課金) | 加入者 | チャージ数 + 保持期間の課金 | 保持期間より前に届いた課金は、直前のチャージに合計として畳む。チャージは基準の1件を残す。最近届いた記録より後の時刻のものは畳まない |
| 料金表 | ブロードキャスト | タリフ × 版(小さい) | 消さない |
| 連番、開いている抜け、見たファイル | 流れ + 装置 | 装置数 × 保持期間のファイル数 | そのキーに届いた時刻(`arrived_at`)で |
| 精算の合計(サービス・rating_group ごと)、足し込んだ行、ファイルを読み終えた印 | 相手・日 | 小さい | 実時間の TTL(日が過ぎると次の記録が来ないため) |
| アラーム | alarm_id | 場所 × 時間帯 | 実時間の TTL(同上) |
| 退けた行の確認 | ファイル | 退けた行の数 | 実時間の TTL(同上) |

- 5,000万加入者で大きくなるのは加入者ごとの状態。利用記録そのもの(1件 数百バイト)が「加入者 × 保持期間の記録数」だけ並ぶ。保持期間 7日、1日 20件なら加入者あたり約 140件、合計は約 70億件で、数 TB の規模になる(概算。実測はしていない)。料金表が後から届いても結果が変わらないようにするため、判定済みの利用も保持期間のあいだ持っている(前は料金表を待つ利用だけだった)。メモリには載らないので、コンテナでは RocksDB(増分チェックポイント)を使い、並列度を上げて分ける。キーは `sub_token` なので偏りは小さい。保持期間は `CHECKS_RETENTION_HOURS` で縮められる。
- **保持期間の測り方**: 加入者ごとの状態は、記録が書いている時刻(`start_time` など)ではなく「届いた時刻」(Kafka が `ra.*` の記録に付けた時刻)で測る。基準は Flink のウォーターマークで、読んでいる全パーティションのうち、届いた時刻で最も遅れているものを表す。演算子は記録が届いたときにその値を読むだけで、タイマーは使わない。止まっていたあとに何日分もまとめて読むと、トピックやパーティションごとに読む速さが違い、チャージだけが何日も先に進むことがある。記録の時刻で測っていたときは、そこで相手(利用)がまだ読まれていないのに状態を消し、`BALANCE_CONTINUITY` が開いたまま残った(実物の Kafka での 14日分のまとめ読みで 206件)。届いた時刻はパーティションの中で前に戻らないので、まとめ読みの長さや読む順に関係なく、順に届いたときと同じ結果になる。
- **静かなパーティション**: 進み具合は `ra.usage` と `ra.recharge` のパーティションだけで決める(ファイル、ログ、精算、退けた行、料金表の入力は進み具合を縛らない)。「しばらく記録の無いパーティションを計算から外す」仕組み(Flink の `withIdleness`)は使わない。実時間で外すと、まとめ読みの途中で1つのパーティションの読み取りが止まったとき(ブローカーの切り替え、取得の遅れ)に進み具合が跳び、止まっていたパーティションの記録が届く前に状態を消してしまう。そのかわり、記録が1件も来ないパーティションがあると進み具合は止まり、掃除は行われない(検知は止まらず、結果も変わらない。状態は増え、`CHECKS_STATE_TTL_DAYS` で消える)。`ra.usage` と `ra.recharge` はキーが加入者なので、動いている系で空のパーティションが続くことは考えにくい。実物のブローカーで1パーティションだけを止める試験はしていない。
- **届く順で変わらないようにしてあるもの**: 重複課金は、同じ装置のファイルなら連番(同じファイルなら行番号)の小さいほうを元、大きいほうを重複とする(届いた順では決めない)。連番の抜けは「届いていない番号の続き」ごとに finding 1件で、対象はその続きのすぐ後ろのファイル。
- ファイル・装置・相手をキーにする演算子は量が小さく、並列度 1〜2 で足りる。アラームの足し込みは finding の量に比例する。
- intake の状態は読みかけのファイルの文脈だけ(ファイル数に比例。末尾行で消える)。

## 状態なしで始めるとき

チェックポイントやセーブポイントから再開するときは、読み取り位置も状態もそこから戻る(下の設定は使われない)。状態なしで始めるときの振る舞い:

| ジョブ | 既定 | 何が起きるか |
|---|---|---|
| checks | `ra.*` を全部先頭から読む(`CHECKS_START_FROM=earliest`) | 状態を作り直し、同じ `finding_id` / `alarm_id` で同じ結果を出し直す(下流は後の値が勝つ)。誤った finding は出ないが、トピックに残っている分を全部読む時間がかかり、`ra.finding` / `ra.alarm` に同じ内容がもう一度書かれる。読み直しの途中は、アラームの件数が増えていく途中の値で見える |
| checks | `CHECKS_START_FROM=committed` を明示したとき | 前回のグループの位置から読む。料金表だけは必ず先頭から読むので料金の判定は正しいが、それより前の記録で作った状態は無い: 再送の確認(止める前に届いた記録の再送を新しい記録として検査する)、重複課金の元、残高の台帳(最初のチャージは比べる相手が無く判定しない)、連番(抜けを1回見逃すか、振り直しと見る)、精算の合計(こちらの合計が小さく出て **誤った `SETTLEMENT_MISMATCH` になる**)、アラームの足し込み(**0 から数え直した件数で下流の値を上書きする**)。誤った結果を出しうるので、既定にしていない |
| intake | 前回のグループの位置から読む(位置が無ければ先頭) | 読みかけのファイルの文脈(先頭行の内容、届いた件数)が無い。止めたときに読みかけだったファイルの残りの行は `ne_token` `file_seq` が null で出て、末尾行では届いた件数が合わず **誤った `FILE_COUNT_MISMATCH` が1ファイルにつき1件出うる**。先頭から読み直せば誤りは無いが、`ra.*` に全部がもう一度出る(checks は再送として捨てる)。intake は状態なしで始めないこと(チェックポイントを残して再開する)。ここは直していない |

`ra.tariff` は `tariff_id` をキーにした圧縮トピックなので、圧縮後は古い版が消える。状態なしで先頭から読み直すと、古い版の有効期間の利用は「その時刻に有効な版が無い」として `UNRATED_USAGE` になる(誤り)。直すには取り決めの変更が要る: キーを `tariff_id` + `doc_version` にする(または圧縮しない)。

## トランザクションの期限

- intake と checks の書き込みは、チェックポイントが完了したときに確定するトランザクション。ジョブが止まっている間、確定前のトランザクションは開いたままで、`transaction.timeout.ms`(`KAFKA_TRANSACTION_TIMEOUT_MS`、既定 900,000 ms = 15分)を過ぎるとブローカーが取り消す。
- 既定値は、ブローカーの `transaction.max.timeout.ms` の既定(15分)と同じで、ブローカーを変えずに設定できる上限。これより長くするには、ブローカーの `transaction.max.timeout.ms` を先に上げる(上げずに長い値を渡すと、起動時に Kafka が断る)。チェックポイント間隔以下の値は起動時に断る。
- **限界**: チェックポイントは完了したが、その確定(コミット)がブローカーに届く前にジョブが落ち、期限より長く止まっていた場合、再開時の確定は失敗し、そのチェックポイント間隔ぶんの出力が失われる(読み取り位置は進んでいるので、読み直されない)。Flink はこれを警告のログにするだけでジョブは続く。
- **復旧の訓練で確かめること**(していない): チェックポイントの完了直後にジョブを落とし、期限より長く止めてから再開する。(1) ログに確定の失敗(`ProducerFencedException` / `InvalidPidMappingException` / transaction の timeout)が出るか、(2) `op.*` の行数と `ra.*` の記録数 + `ra.reject` の数が合うか、(3) 合わないときに、1つ前のチェックポイントから再開し直して埋まるか。止まる時間が期限を越えそうな運用(夜間の停止など)なら、ブローカーの上限と合わせて期限を延ばす。

## 定数の一覧

検知のしきい値(人が調整する値)は無い。残っている定数は、状態の長さ、入力の検証、仕組みの都合のもの。

| 定数 | 値 | どこ | 効き方 |
|---|---|---|---|
| 保持期間 | 168 時間(`CHECKS_RETENTION_HOURS`) | checks | これより遅れて届いた相手とは突き合わせない(再送、重複課金、残高、料金表の判定し直し、連番)。短くすると状態は減り、遅れに弱くなる |
| 掃除の間隔 | 保持期間の 1/8 | checks 加入者 | 進み具合がこれだけ進むごとに、その加入者の古い項目を消す。結果には効かない(消すのが最大でその分遅れる) |
| 加入者の状態の TTL | 30 日(`CHECKS_STATE_TTL_DAYS`、保持期間の2倍以上) | checks 加入者 | 記録の来なくなった加入者の状態を消す。次に記録が来たとき、最初のチャージは比べる相手が無い(新しい加入者と同じ)。進み具合が 30日より長く止まったときは、動いている加入者の台帳も捨てられ、残高の検査が1回抜ける |
| 精算 / アラーム / 退けた行の TTL | 45 / 30 / 7 日 | checks | 実時間。アラームの状態が消えたあとに届いた訂正・解消は、足し込み先が無いので出さずに数える(metric `alarmUpdateAfterExpiryDropped`)。消えたあとに新しい finding が届くと、同じ `alarm_id` が件数 1 から出直す(30日より遅れた記録だけ。下流の値を小さい件数で上書きする。直していない) |
| アラームの区切り | 1 時間(出来事の時刻) | checks | `alarm_id` の一部。取り決めの値 |
| 加入者数の概数 | HyperLogLog レジスタ 1024 個 | checks アラーム | `subscribers` の誤差は約 3% |
| 同じ時刻のチャージ | 1ミリ秒に 1000 件まで | checks 加入者 | 並びのキーの作り。越えることは想定していない |
| 連番の一巡の判定 | 最大値の半分 | checks ファイル | 番号が戻ったとき、前向きの距離が半周より短ければ一巡、そうでなければ遅れたファイルか振り直し。前に進んだ番号でも半周以上の飛びは、一巡の前のファイルが遅れて届いたものとして無視する(metric `filesFromBeforeWrap`) |
| 時計のずれの許容幅 | 300 秒(`INTAKE_MAX_CLOCK_AHEAD_SECONDS`) | intake | 記録の時刻が届いた時刻(Kafka の時刻)よりこれ以上先なら `EVENT_TIME_IN_FUTURE` で退ける。利用はファイルの作成時刻より後でも退ける。根拠は NTP で合わせた装置の時計のずれ(秒の単位)に余裕を見た値で、検知のしきい値ではない。先の日付の記録を通すと、その加入者の残高の台帳が畳めなくなる |
| ファイルの文脈の TTL | 168 時間 | intake | 末尾行の来ないファイルの文脈を消す |
| ID の長さ | 80 文字まで | intake | `record_id` などの形の検証 |
| 数字の並び | 7桁以上(ID の欄)、10桁以上(自由文) | masking | これ以上の数字だけの値は識別子と見て、通さない / トークンにする |

## Windows で確かめたこと

- `mvn -q package`: 86件(masking 12、intake 22、checks 48、local 4)のうち 85件成功、1件は Kafka が要るので飛ばした(`GeneratedDataIT.t3`)。checks には、セーブポイントを取って止め、そこから再開して、止めなかったときと同じ結果になることを確かめるテスト(`ChecksRestoreIT`、hashmap)がある。状態の形と入力の uid を変えたので、**これより前のチェックポイントからは checks を再開できない**(状態なしで始めて、先頭から読み直す)。MiniCluster(並列度 2、チェックポイントあり)と Flink のテスト用の枠で、実物の演算子を動かしている。
- **RocksDB はこの PC では動かなかった**(`librocksdbjni-win64.dll: Can't find dependent libraries`)。テストと LocalRunner は、読めないと分かったら `hashmap` に切り替える。RocksDB での動作は Linux のコンテナで確かめる必要がある(未確認)。
- Kafka の実物(`.tools/kafka_2.13-4.4.0` を別ポートで一時的に起動)に対して `run-local.sh` を動かし、`op.*` に入れた行が `ra.*` に出て、finding 5件とアラーム 5件がトランザクションで確定すること、平文が出力とログに無いこと、止めて起動し直すとチェックポイントから続き、出力が増えないことを確かめた。
- 確かめていないこと: クラスタへの jar の投入、RocksDB、処理の途中(トランザクション未確定)で落としたときの復旧、並列度 2 以上での Kafka 実行、大量データでの性能。

## 分かっている限界

- 保持期間より前に届いた `record_id` がもう一度届くと、新しい記録として検査される(再送として捨てられない)。
- 保持期間より遅れて届いたチャージは、前後の課金を分けられないので、そのチャージと次のチャージの残高のつながりは判定しない(metric `balanceUnverifiable`)。
- チャージが届いてから保持期間のあいだに届かなかった課金は、あとで届いても `BALANCE_CONTINUITY` の判定をやり直さない(finding は開いたまま。metric `balanceLateUsage`)。
- 装置が違う記録どうしの重複課金は、どちらが元かをファイルの連番で決められないので、先に届いたほうを元とする。
- 入力に Kafka の時刻が無いとき(テストで並びを直接渡すとき)は進み具合が無いので、加入者ごとの状態は消えない。
- 料金表の版が届くと、全加入者の保持している利用を回って、そのタリフでその版の有効開始以降のものを判定し直す。料金表の版が届くのはまれという前提で、届いた瞬間の処理は重い(5,000万加入者での時間は測っていない)。保持期間より前に届いた利用は判定し直せない。
- 起動直後など、料金表より先に大量の利用を読むと、いったん `UNRATED_USAGE` が大量に出て、料金表が届いたときに解消される(生成データで料金表を最後に渡すと 48,772件)。最後の結果は同じだが、その間は下流に見える。
- `ra.tariff` は `tariff_id` をキーにした圧縮トピックなので、圧縮後は古い版が消える(「状態なしで始めるとき」)。
- 連番が、これまでに見た最も小さい番号より下に振り直されると、振り直しではなく「前の番号が遅れて届いた」と区別できず、間が抜けとして出る。
- 精算ファイルを読み終えた印は、`ra.file` の TRAILER とファイル名 `STL_<partner>_<YYYYMMDD>.csv` の日付から作っている。`ra.file` に利用日の欄は無いので、名前がこの形でないファイルでは、行を落とした精算は見えない。1つのファイルに複数の日が入る場合も同じ。取り決めに `ra.file.usage_date`(精算のとき)を足すのがよい。
- 相手が精算ファイルそのものを送ってこない日は、タイマーを使わないので分からない(次の日のファイルが届いたときに連番の抜けとして分かる)。
- 行番号の無い `ra.settlement`(古い形)は再送と別の行を区別できないので、合計せずに後の値で置き換える。
- 末尾行が来ないファイル(途中で切れたファイル)は、タイマーを使わないので `FILE_COUNT_MISMATCH` にならない。連番の抜けは、次のファイルが届いたときに分かる。
- ファイルの時刻は `ra.file` に `arrived_at` しか無いので、ファイル系の finding の `event_time` は到着時刻。 そのため、まとめ読みではファイル系のアラーム(`FILE_SEQUENCE_GAP`、`FILE_COUNT_MISMATCH`)が、読んだ時刻の1時間にまとまる(14日分で 49件が 1アラーム)。出来事の時刻で分けるには `ra.file` にファイルの作成時刻が要る(取り決めの変更)。
- 精算の行より後に利用が届くと、届くたびに訂正の finding が出る。
- アラームは finding 1件ごとに出し直すので、finding が多い時間帯は `ra.alarm` の書き込みも多い(まとめて出すにはタイマーが要る)。
- 状態の置き場を変えると(rocksdb ⇔ hashmap)、前のチェックポイントからは再開できない。

## 追記: ログの属性と、生成データでの確認

- ログの属性は、種類の決まった鍵(`msisdn` / `*_msisdn`、`imsi`、`imei`、`cell` / `cell_id`、`account` 系)を最初に鍵の名前でトークンにする。`cell` には `attrs.cell_cluster` を足す。同じ値が本文やほかの属性に書かれていれば同じトークンに置き換え、行ごとの最後の確認(平文が残っていれば行を退ける)にもその値を含める。`file` と `record` はそのまま。取り決めは `docs/contracts.md` 5章 `ra.log`。
- `local/src/test/.../GeneratedDataIT` は、`data/generated`(simulator の出力、全14日)を intake と checks に MiniCluster で通し、退けた行が無いこと、`seeded_sensitive.json` の平文が出力に無いこと、control ごとの件数が `ground_truth.json` と `eval.label` に合うことを確かめる。件数は `local/target/generated-data-report.txt` に出る。`data/generated` が無ければ飛ばす。
