# コンポーネントどうしの取り決め

この文書は、コンポーネントの境目で受け渡すものを決める。実装はこの文書に従う。変えるときは、先にこの文書を直す。

## 1. 全体

```
事業者側(代役: simulator/)
  ├─ Kafka op.*  ……… 平文。事業者の持ち物
  ├─ landing/ ………… 平文のファイル(加入者台帳、苦情、タリフ PDF、参照表)
  └─ OCS の代役 ……… 残高、料金設定、補償の API

平文を扱う場所(clear zone)
  ├─ pipeline/intake(Flink) …… op.* → マスク → ra.*
  ├─ racopilot.docintake ………… landing/ → 保管庫、ra.tariff、文書の検索
  ├─ racopilot.vault ……………… トークン ↔ 平文。解除はここだけ
  └─ racopilot.executor ………… 承認済みの是正を OCS に送る

マスク済みだけが流れる場所
  ├─ Kafka ra.*
  ├─ pipeline/checks(Flink) …… 到着時の検査 → ra.finding、ra.alarm
  ├─ racopilot.loader …………… ra.* → 分析用のストア
  ├─ racopilot.degree ………… 程度側のキャッシュのリフレッシュと、表(問い合わせの時に作る)
  ├─ racopilot.detector ………… アラームをまとめる、影響
  ├─ racopilot.api ……………… 画面と copilot の API
  └─ console/ ………………… 画面
```

言語: `pipeline/` は Java 17 + Flink 2.3。`simulator/` と `services/` は Python 3.12。`console/` は TypeScript。

## 2. 動かし方

コンテナの構成(`deploy/compose.yaml`)だけ。Kafka、Flink(管理役1、処理役1)、ClickHouse、PostgreSQL、Qdrant をコンテナで動かす。
コンテナなしで全部を起こす仕組みは持たない。

環境変数:

| 名前 | 例 |
|---|---|
| `KAFKA_BOOTSTRAP` | `localhost:9092` |
| `PG_DSN` | `postgresql://ra:…@localhost:5432/ra` |
| `VAULT_PG_DSN` | 保管庫専用の PostgreSQL |
| `ANALYTICS_URL` | `clickhouse://host:8123/ra`(必須) |
| `QDRANT_URL` | `http://qdrant:6333`(無ければ、検索はキーワードだけで答える) |
| `MASK_KEY_FILE` | マスク用の鍵ファイル(clear zone のみ) |
| `VAULT_KEY_FILE` | 保管庫の暗号鍵ファイル(vault のみ) |
| `VAULT_URL` | 保管庫のサービスの URL(公開 API がマスクの解除に使う。API は保管庫をこれ経由でしか使わず、`VAULT_PG_DSN` と `VAULT_KEY_FILE` を持たない) |
| `VAULT_SERVICE_TOKEN_FILE` | 保管庫のサービス用の資格情報のファイル(公開 API と vault) |
| `JWT_KEY_FILE` | API の署名鍵 |
| `LANDING_DIR` | `data/landing` |
| `REF_DIR` | 参照表の場所(`number_series.csv`、`cells.csv`) |
| `OPENAI_API_KEY` / `KEY_VAULT_URL` | OpenAI の API キー。直接渡すか、Key Vault の秘密 `openai-api-key` から読む(VM はマネージド ID で読む)。どちらも無ければ copilot は縮退モード |
| `OCS_URL` | `http://localhost:8090` |

鍵はファイルか環境変数で渡す。コードと設定ファイルに書かない。

## 3. マスク(Java と Python で同じ結果になること)

```
h(domain, value) = BASE32( HMAC_SHA256(key, domain + 0x1F + value) ) の先頭12文字(大文字、パディングなし)
```

| 種類 | 正規化 | トークン |
|---|---|---|
| MSISDN | 数字だけにし、先頭の `91` か `0` を除いて10桁 | `{先頭2桁}XX-{circle}-SUB_{h("msisdn", 10桁)}` |
| IMSI | 数字だけ | `IMSI_{h("imsi", v)}` |
| IMEI | 数字だけ | `IMEI_{h("imei", v)}` |
| 口座番号 | そのまま | `ACC_{h("account", v)}` |
| セル ID | そのまま | `CELL_{h("cell", v)}`。別に `cell_cluster`(例 `C-118`)を付ける |
| ホスト名 | 小文字 | `NE_{h("ne", v)}` |
| IPv4 a.b.c.d | そのまま | `NET_{h("subnet","a.b.c")の先頭8}.{h("host","a.b.c.d")の先頭4}`。同じ /24 は前半が同じになる |

- `circle` は番号帯の表(`number_series.csv`: `prefix4,circle`)で先頭4桁から引く。無ければ `CIRCLE00`。
- `cell_cluster` と circle は `cells.csv`(`cell_id,lat,lon,cell_cluster,circle`)から引く。無ければ `C-000`。緯度経度は clear zone の外に出さない。
- KYC(氏名、住所)は保管庫だけに置く。身分証の番号は取り込み時に捨てる。
- ログの秘密(`api_key=…`、`password=…`、`secret=…`、`token=…`、`Authorization: Bearer …`)は値を `[REMOVED]` に置き換える。
- 自由文(苦情、ログの本文)は、10桁以上の数字の並び、メールアドレス、IPv4、ホスト名(`*.opnet.example`)を上の規則でトークンにするか `[REMOVED]` にする。12桁(Aadhaar)と PAN 形式(`[A-Z]{5}[0-9]{4}[A-Z]`)は `[REMOVED]`。

試験用の鍵 `test-key-not-for-production`(UTF-8)での値。Java と Python の両方のテストに入れる:

| 入力 | 結果 |
|---|---|
| `h("msisdn","9820012345")` | `I4LO4P5GFFQE` |
| MSISDN `+91 98200 12345`、circle `CIRCLE07` | `98XX-CIRCLE07-SUB_I4LO4P5GFFQE` |
| IMSI `404200123456789` | `IMSI_RPLK5R3BBULH` |
| セル `MH-MUM-04512` | `CELL_7JQENLK6T53B` |
| ホスト `med-gw-01.blr.opnet.example` | `NE_ORGYTPFI2TTR` |
| IP `10.12.3.4` | `NET_2BDR2ZW4.XAY2` |
| IP `10.12.3.99` | `NET_2BDR2ZW4.4NMI` |

## 4. 事業者側が出すもの(平文)

### 4.0 届き方(2026-12-14 に本人が決めた: ファイルの仮説)

本物の通信会社に合わせる。

- **利用記録と精算はファイルで届く。** 中継の仕組み(利用記録)と相手先(精算)が、受け取る側の inbox(SFTP の inbox に
  当たる場所。この構成では `data/runtime/inbox/`)にファイルを置く。置き方は、隠した名前(`.<名前>.part`)で書き終えて
  から本当の名前に付け替える。付け替えた時が届いた時で、ファイルの時刻(mtime)がその時刻になる。
  場所は `usage/<装置>/USG_….csv|.dat` と `settlement/STL_<相手先>_<利用日>.csv`。
- **受け取る側の collector**(`racopilot.collector`、平文のゾーン)が、完成したファイルを届いた順(ファイルの時刻、名前)に
  拾い、1行ずつ `op.usage.csv` `op.usage.fw` `op.settlement` に入れる。Kafka の記録の時刻はファイルの時刻。送り終えた
  ファイルは消す(中身は Kafka にある)。名前の分からないファイルは送らず、`data/runtime/rejected/` に移して残す。
- **チャージとログは1件ずつ流れてくる。** チャージの仕組みと各装置が、`op.recharge` `op.log` に直接流す。
- 事業者側の代役は送り手 `opsim-engine`(Azure Container Apps)。過去の14日を偽の時計で作って届け、その続きを「いま」で
  作り続ける(`docs/live-operator.md`)。どちらも上の届き方で届ける(ファイルは受ける側の SFTP の受け口に置く)。

### 4.1 Kafka `op.*`

値は1行の文字列。ヘッダ `line_no`(1始まり)。利用記録と精算は collector が書き、キーは、利用記録はファイル名
(ファイルの中の順序を保つため)、精算は相手先。チャージは msisdn、ログはホスト名。Kafka の記録の時刻は届いた時刻
(ファイルはファイルの時刻、チャージとログは出来事の時刻)。

**`op.usage.csv`** ファイル名 `USG_<ne_host の先頭ラベル>_<YYYYMMDD>_<seq6桁>.csv`

```
#HDR,<file>,<ne_host>,<seq>,<created_utc>
<record_id>,<msisdn>,<imsi>,<imei>,<service>,<start_time>,<quantity>,<cell_id>,<tariff_id>,<rated_amount>,<rating_group>,<partner_id>,<gt_incident_id>
#TRL,<file>,<record_count>
```

**`op.usage.fw`** ファイル名 `…_<seq6桁>.dat`。固定長。先頭1文字が種別。

| 種別 | 桁 |
|---|---|
| `H` | file(40) ne_host(40) seq(6) created_utc(20) |
| `D` | record_id(20) msisdn(13) imsi(15) imei(15) service(7) start_time(20) quantity(12) cell_id(14) tariff_id(8) rated_amount(10) rating_group(12) partner_id(8) gt_incident_id(8) |
| `T` | file(40) record_count(8) |

文字は左詰めで空白埋め、数値は右詰めで空白埋め。空の `rated_amount` は未課金を表す。

- `service`: `voice` `sms` `data` `roaming`
- `rating_group` と単位: `local` `std`(voice、秒)、`sms`(件)、`default` `zr-social` `zr-edu`(data、KB)、`roam-voice`(秒)`roam-data`(KB)`roam-sms`(件)
- `start_time` は UTC の `YYYY-MM-DDTHH:MM:SSZ`
- `partner_id` は roaming のときだけ
- `gt_incident_id` は評価専用。取り込みで切り離して `eval.label` に流す。検知はこれを読まない

**`op.recharge`** キーは msisdn。値は JSON:
`{"recharge_id","msisdn","channel":"retail|wallet|partner","amount","balance_before","balance_after","timestamp"}`

**`op.log`** キーはホスト名。値は1行:
`<ts> host=<fqdn> ip=<ipv4> level=<L> comp=<mediation|charging> event=<E> <k=v …> msg="<自由文>"`

| event | 属性 |
|---|---|
| `FILE_CLOSE` | `file` `seq` `records_in` `records_out` |
| `TARIFF_RELEASE` | `tariff` `config_version` `released_by` |
| `RATING_ERROR` | `record` `reason` |
| `PARTNER_SYNC` | `partner` `status` |
| その他 | 自由 |

**`op.settlement`** キーは partner_id。ファイル名 `STL_<partner>_<YYYYMMDD>.csv`
```
#HDR,<file>,<partner_id>,<usage_date>
<partner_id>,<usage_date>,<service>,<rating_group>,<record_count>,<settled_amount>
#TRL,<file>,<line_count>
```

### 4.2 `landing/`(平文のファイル)

- `subscribers.csv`: `msisdn,imsi,imei,account_no,name,address,id_doc_no,circle,tariff_id,activation_date,status,…`
  全件で届く(差分ではない)。`activation_date` は今の持ち主の開通日で、番号が別の人に割り当て直されると変わる。前の台帳にあって
  今回の台帳に無い番号は解約として扱う。
- `complaints/*.txt` `*.eml`: 先頭にヘッダ行(`complaint_id:` `msisdn:` `received_at:` `channel:` `circle:` `plan:`)、空行のあとに本文
- `tariffs/*.pdf`: タリフ文書。1ファイルが1つの版
- `ref/number_series.csv` `ref/cells.csv` `ref/network_elements.csv`

### 4.3 OCS の代役(HTTP)

- `GET /balances/{msisdn}`
- `POST /credits` `{idempotency_key, msisdn, amount, reason}` → 同じキーは同じ結果を返す
- `POST /credits/{id}/reverse`
- `GET /tariff-config/{tariff_id}` / `POST /tariff-config/{tariff_id}/rollback` `{to_version}`
- `POST /settlement-holds` `{partner_id, usage_date}` → `{hold_id, partner_id, usage_date, status: "held", created_at}`。同じ相手先と日は同じ保留(解いた後なら、また止める)
- `POST /settlement-holds/{hold_id}/release` → 保留を解く(`status: "released"`。何度呼んでも同じ結果。無い保留は 404)
- `POST /faults` 障害の注入(試験用)

## 5. マスク済みの記録(Kafka `ra.*`、値は JSON)

時刻はすべて UTC の ISO 8601。金額は小数2桁の数値。Flink の書き込みはトランザクションで行い、読む側は `read_committed`。

**`ra.usage`**(キー `sub_token`)
```
record_id, sub_token, imsi_token, imei_token, circle, service, rating_group, unit,
start_time, quantity, cell_token, cell_cluster, tariff_id, rated_amount(null 可),
partner_id(null 可), ne_token, source_file, file_seq, line_no, format("csv"|"fw"), arrived_at
```

**`ra.recharge`**(キー `sub_token`)
`recharge_id, sub_token, circle, channel, amount, balance_before, balance_after, ts, arrived_at`

**`ra.file`**(キー `source_file`)
`source_file, stream("usage.csv"|"usage.fw"|"settlement"), ne_token(null 可), partner_id(null 可), file_seq(null 可), kind("HEADER"|"TRAILER"), declared_count(null 可), arrived_count(null 可), created_at(null 可), arrived_at`

`created_at` は利用記録のファイルの先頭行の `created_utc`(先頭行と末尾行の両方に付ける)。精算のファイルと、先頭行の無いファイルでは null。

**`ra.log`**(キー `ne_token`)
`ts, ne_token, net_token, level, component, event, attrs{…}, message(マスク済み), arrived_at`
`attrs.file` と `attrs.record` は、ID かファイル名の形で、識別子の形(電話番号などの数字だけの並び、IP、ホスト名、セル ID)でなければそのまま。そうでなければ3章の自由文の規則でトークンにし、それでも識別子に見えれば `[REMOVED]`。 種類の決まった属性は、ほかの規則より先に鍵の名前でトークンにする: 名前に `msisdn` を含む鍵 → MSISDN のトークン、`imsi` / `imei` を含む鍵 → それぞれのトークン、`cell` を含む鍵(`cell_id` `target_cell` など)→ `CELL_…`(あわせて `attrs.cell_cluster` を足す)、`account` / `acct` を含む鍵 → `ACC_…`。それ以外の属性の値と、本文に同じ値が書かれている箇所は、3章の自由文の規則で消す。

**`ra.settlement`**(キー `partner_id`)
`partner_id, usage_date, service, rating_group, record_count, settled_amount, source_file, line_no, arrived_at`

**`ra.reject`**(キーは入力の種類)
`source, source_file, line_no, reason, arrived_at, ne_token`(ファイルを出した装置のトークン。分からなければ null)。行の中身は載せない。
退けた利用の行から読める欄があれば足す(どれも無ければ null): `record_id, sub_token`(番号はトークンにする)`, event_time,
partner_id, usage_date, service, rating_group, rated_amount`。事業者の課金システムは退けた行も課金し、相手先は精算に数えるので、
検査はこれを残高の台帳と精算の突き合わせに入れる(入れないと、こちらが退けただけの差が、残高や精算の不一致に見える)。
端末・IMSI・セルの欄は読まない。欄の数(固定長は長さ)が合わない行は、欄の位置が分からないので何も足さない。

**`eval.label`** 評価だけが読む。検知の側は読まない。2種類の書き手がいる。
- 取り込み(キー `record_id`): `record_id, gt_incident_id`。ラベルの付いた記録1件ごと。
- 通信会社の代わり `opsim-engine live`(キーは障害の ID かファイル名): `injection_id, event("start"|"stop"|"file"), …`。
  起こした障害、止めた障害、その障害が当たったファイル(`docs/live-operator.md`)。

**`ra.tariff`**(キー `tariff_id`、docintake が出す。圧縮トピック)
```
tariff_id, doc_version, effective_from, name, circles[], pack_price,
rates[{service, rating_group, unit, unit_size, price_per_unit}],
zero_rated_groups[], source_doc, clauses[{clause_id, page, text}]
```
料金の計算: `ceil(quantity / unit_size) * price_per_unit`。`rating_group` が `zero_rated_groups` にあれば 0。

**`ra.finding`**(キー `sub_token`。無ければ `source_file` か `partner_id`)
```
finding_id, control, ref_type("usage"|"recharge"|"file"|"log"|"settlement"), ref_id,
sub_token(null 可), dims{service, rating_group, tariff_id, ne_token, circle, cell_cluster, partner_id, source_file},
event_time, expected, actual, delta, detail{…}, detected_at
```
`delta` は金額。正は加入者から取りすぎ、負は取り漏れ。金額にならないものは null。

**`ra.alarm`**(キー `alarm_id`。同じ ID の後の値が前の値を置き換える)
```
alarm_id, control, dims{…}, bucket_start,
count, amount_over, amount_under, subscribers(概数), first_event_time, last_event_time,
first_detected_at, updated_at, status("open"|"cleared"), sample_refs[5件まで]
```
`alarm_id` は `control + dims + bucket_start(1時間)` のハッシュ。同じ場所・同じ時間帯の finding は1つのアラームに足し込む。
アラームを作るのは確定側(Flink)だけ。程度側はアラームを作らない(5.2)。

**`ra.loaded`**(キー `source_file`。store-loader が、ストアに入れてオフセットを進めた後に出す)
```
source_file, count(このバッチでストアに入れた、そのファイルの利用・精算の記録), loaded_at
```
ライブの画面の「ストアへ」に使う。落ちて同じバッチを読み直すと同じ件数がもう一度出るので、読む側はファイルの件数で抑える。

### 5.1 確定側の検査(control)

| control | きっかけ | 判定 |
|---|---|---|
| `UNRATED_USAGE` | 利用記録 | `rated_amount` が空、または `tariff_id` が料金表にない |
| `RATING_MISMATCH` | 利用記録 | 料金表から計算した金額と `rated_amount` が違う |
| `INVALID_ZERO_RATING` | 利用記録 | 0円で課金されているが、そのタリフは zero-rated にしていない |
| `DUPLICATE_CHARGE` | 利用記録 | 同じ加入者・サービス・開始時刻・量で、別の `record_id` が既にある |
| `RECHARGE_ARITHMETIC` | チャージ | `balance_before + amount ≠ balance_after` |
| `BALANCE_CONTINUITY` | チャージ | 前回のチャージ後の残高 − その後の課金の合計 ≠ 今回の `balance_before` |
| `FILE_SEQUENCE_GAP` | ファイルの HEADER | 同じ装置・同じ流れで連番が飛んだ |
| `FILE_COUNT_MISMATCH` | ファイルの TRAILER | 宣言した件数と届いた件数が違う |
| `MEDIATION_IN_OUT_DIFF` | ログ `FILE_CLOSE` | `records_in ≠ records_out` |
| `SETTLEMENT_MISMATCH` | 精算の行 | 相手の件数・金額と、こちらの合計が違う |
| `PARSE_REJECT` | `ra.reject` | 解釈できない行が届いた |

同じ `record_id` がもう一度届いた場合は再送として捨てる(アラームにしない)。

### 5.2 程度側

程度側は、確定側(1件で白黒がつくもの)で拾えないものだけを見る。1件では言い切れず、量や届き方の変化としてしか
現れないもの(「ある装置の data の記録が 9 割減った」など)。アラームは自動では作らない。表を、人か見張りの
エージェントが問い合わせて見る(`GET /degree/tables`、copilot のツール `get_degree_tables`。同じものを読む)。

**持ち方(ClickHouse)**
- 生の記録(`usage` など)を持つ。調査で、どの切り口・どの幅でも引ける。起きた時刻を持つ記録は「起きた時刻, ID」で並べる。
- 利用の記録は、計算結果のキャッシュ `usage_bucket` も持つ(`racopilot.degree.cache`)。キーは (起きた時刻の区切り,
  届いた時刻の区切り, 軸, 軸の値)。区切りの幅は `BUCKET_SECONDS`(いまは 60 秒)。比べる幅ではなく、持ち方の細かさ。
  幅は問い合わせる側が決める。区切りの幅を変えたら、キャッシュを全部作り直す(`rebuild_all`)。
- キャッシュは区切りごとに、生の記録のその範囲を、同じ ID を1件に畳んで(`FINAL`)数え直し、置き換える。足し込みは
  しない。同じ ID は同じ記録の再送で、起きた時刻も同じ(5.1)なので、必ず同じ区切りで1件に畳まれる。版は作り直しを
  始めた時刻で、新しい版が残る。数え直して無くなったキーは「消した」マーカーで置き換える。読む側は `FINAL` で読む。
- どの区切りを作り直すか: リフレッシュ(`python -m racopilot.degree.refresh`、取り込みとは別のプロセス)が、生の記録の
  `loaded_at`(ストアに入った時刻)が前回のリフレッシュより後の行の区切りを作り直す。入れ直した行も入った時刻は新しいので
  拾える。リフレッシュの間隔(`DEGREE_REFRESH_SECONDS`)は、キャッシュがどれだけ遅れて新しくなってよいかの値で、検知の線
  ではない。
- 冪等: 届け方は「少なくとも1回」でよい(事業者の再送、loader の再起動、Kafka の流し直し)。書き込みはキーで
  置き換えるだけ。キャッシュはいつでも生の記録から作り直せる(照合は `check_against_raw`)。ClickHouse の書き込みで
  動く集計(Incremental Materialized View)は使わない(同じ記録が別のかたまりで2回入ると、二重に足すため)。
- キャッシュが持つ値: 件数、利用量、届くまでの時間の合計、加入者の数(`uniq` の概算)。課金額と未課金の割合は
  持たない(確定側が1件ごとに見る)。
- チャージ・ログ・ファイル・精算はキャッシュを作らず、生の記録(`FINAL`)から直接数える。

**表(`racopilot.degree.tables`)**
- 問い合わせる側が決めるもの: 終わり `end`、幅 `width`、時点 `as_of`(既定は `end`)、比べ方 `bases`
  (`day` = 前の日、`week` = 前の週の同じ曜日)、並べる基準 `rank_by`、絞り込み、件数。
- いま: `[end − width, end)` に起きた分のうち、`as_of` までに届いていた分。
- 過去: 同じ幅を比べ方の周期の k 倍だけ前にずらした分のうち、`as_of − k × 周期` までに届いていた分。「その時点で
  分かっていたこと」どうしで比べる(ふだん遅れて届く装置を、いまだけ 0 として比べない)。過去の回数は、ストアに
  ある一番古いデータまでの全部。幅が周期より長い比べ方は使わない。
- 見るものと軸:

| 見るもの | 読む表 | 軸 | 値 |
|---|---|---|---|
| `usage` | `usage_bucket` | all, ne_token, partner_id, cell_cluster, service, circle | 件数、利用量、加入者の数、届くまでの平均時間 |
| `files` | `file_event`(HEADER と TRAILER) | all, ne_token, stream, partner_id | 届き始めたファイルの数(HEADER)、締めの行まで届いたファイルの数(TRAILER)、締めの行が申告した件数、作られてから届くまでの平均時間(`created_at` → `arrived_at`) |
| `recharge` | `recharge` | all, channel, circle | 件数、金額、加入者の数 |
| `log` | `log_event` | all, ne_token, level, ne_token×level, event, component | 件数 |
| `settlement` | `settlement_line` | all, partner_id | 行数、記録件数、精算額 |

- 物差し(線は引かず、並べて返す): 過去の `median` `min` `max`、`z`(中央からの離れ方 ÷ ばらつき。ばらつきは
  中央からの絶対差の中央 × 1.4826、それが 0 なら平均の絶対差 × 1.2533)、`pct`(過去のうち、いまより小さい割合)、
  `ratio`(いま ÷ 過去の中央)。過去が全部同じ値で、いまだけ違えば `beyond: true`。過去が2回未満の比べ方では
  物差しを出さない。届くまでの時間は、届いた記録が無いと「値無し」(0 ではない)。
- 並べる順: `rank_by` の比べ方の `|z|` の大きい順(`beyond` が先頭)。

**決まっていないこと**(`_scratch/to-confirm.md`): 見張りのエージェントの間隔と権限、表を見ておかしいと判断した時に
何を作るか、苦情を見るものに入れる方法。

### 5.3 インシデント(アラームのまとめ)

- **インシデントの状態**: インシデントの件数、題、影響、原因の順位は、開いているアラームだけから作る。開いているアラームが無くなった `open` のインシデントは `cleared` にする(行とアラームの履歴は残る。一覧の「開いている」からは外れる)。そのとき題・影響・原因は「開いているアラームなし」を表す値に書き換え、消える前の姿は `last_open{title, alarm_count, impact, causes, cleared_at}` に残す。同じアラームがまた開けば `open` に戻る。
- **影響を1回だけ数える**: 精算の行(相手先 × 日 × サービス × rating_group)の finding と、その行に入る記録1件ずつの finding は同じお金を指すので、記録1件ずつの finding をそのまま数え(`measured`)、行の差額からは同じ行の記録の finding の合計を引いた残りだけを足す。残りは届いていない記録の分で、数えられないので見積もり(`estimated: true`、`estimate.lines`)として出す。
- **自社の装置で消えた記録の分**: 中継の入出の差(`MEDIATION_IN_OUT_DIFF` の `lost`)、ファイルの件数の差(`FILE_COUNT_MISMATCH` の `missing_count`。同じファイルで両方出たら大きい方)、届かなかったファイル(`FILE_SEQUENCE_GAP` の `missing_count` × その装置のファイル1つあたりの件数)を足した件数に、その装置の消える前の7日の、同じ時間帯(時)に課金された記録1件あたりの額を掛けて、取り漏れの見積もり(`estimate.elements`)として足す。消えた記録には課金されていないので、ほかの finding と二重にはならない。相手先の分(`partner_id` のある finding)は精算の行で見積もるので、ここでは数えない。
- **検知までの時間**: `incident.first_arrival_at`(finding が指す記録のうち最も早く届いたものの `arrived_at`)から `incident.opened_at`(最初のアラームを検知した時刻)まで。
- **検知を呼ぶとき**: loader が届いている分を取り込み終えたとき(たまった分を取り込んでいる途中では呼ばない)。

## 6. ストア

- 業務のストア: `store/postgres/migrations/ra/`(Flyway の版。compose の `migrate` が当てる)
- 保管庫: `store/postgres/migrations/vault/`(同じく `vault-migrate` が当てる)
- 形を変えるときは、新しい版のファイル(`V<次の番号>__<説明>.sql`)を足す。既に当たった版は書き換えない。決まりは `store/postgres/README.md`。
- 分析用のストア: `store/analytics/clickhouse.sql`。表は `usage` `recharge` `finding` `file_event` `settlement_line` `log_event`。列は 5 章の記録と同じ。`record_id` などの ID で重複を除く(同じ記録が2回届いても1件)。程度側のキャッシュ `usage_bucket` もここに置く(5.2)。

## 7. 役割と権限

| 役割 | できること |
|---|---|
| `ra_analyst` | インシデント、程度側の表、影響、検索、是正の提案 |
| `care_agent` | 自分の circle の加入者の請求説明、単発の補償の提案 |
| `partner_agent` `retail_agent` | 自分の経路のチャージ状況だけ。通話履歴と位置は不可 |
| `fraud_investigator` | 上に加えて不正調査のメモ |
| `approver_ops` | 是正の承認(1人目) |
| `approver_finance` | 一括の補償、料金の巻き戻しの承認(2人目) |
| `security_admin` | 監査記録の閲覧、役割の付け外し |
| `unmask` 権限 | 役割とは別に付ける。解除は毎回、監査記録に残る |

- 提案した本人は承認できない。
- 一括の補償と料金の巻き戻しは、`approver_ops` と `approver_finance` の2人が要る。
- 役割を外したら、開いているセッションも次のリクエストから拒否する(リクエストごとに業務のストアで確かめる)。
- 拒否はすべて監査記録に残す。

## 8. API(`racopilot.api`)

すべて `/api/v1`。JSON。書き込みは `Idempotency-Key` ヘッダが必須。入力は型と範囲を検証する。

| | |
|---|---|
| `POST /auth/login` `POST /auth/logout` `GET /me` | |
| `GET /incidents` `GET /incidents/{id}` | 原因の順位、根拠、影響、アラーム |
| `GET /degree/watches`, `GET /degree/tables` | 程度側で見るものと、指定した幅で過去と比べて並べた表 |
| `GET /incidents/{id}/impact` | 加入者数、金額、内訳 |
| `GET /subscribers/{sub_token}/bill` | 利用、チャージ、検査結果 |
| `POST /subscribers/{sub_token}/explain` | 請求の説明(根拠の引用つき) |
| `GET /search` | 文書・過去のインシデント・苦情の検索。`plan` `circle` `date_from` `date_to` |
| `GET /tariffs/changes?days=7` | 料金の変更履歴 |
| `POST /adjustments` `GET /adjustments` `POST /adjustments/{id}/approve` `/reject` `/reverse` | |
| `POST /unmask` | 権限と理由が要る |
| `POST /copilot/sessions` `POST /copilot/sessions/{id}/messages` | インシデントか加入者の案件に結び付く |
| `GET /audit` | |
| `GET /ops/metrics` | 遅れ、エラー率、トークン数と費用、金額の指標 |
| `GET /live/stream?after=<seq>` | ライブの画面の出来事(下の 8.1)。権限は `ops.metrics` と同じ |

### 8.1 ライブの画面の出来事(`GET /live/stream`)

`application/x-ndjson`(1行1 JSON)。鍵はほかの API と同じくヘッダーで送るので、画面は EventSource でなく fetch のストリームで読む。
読むのは隠した後の列(`ra.file` `ra.reject` `ra.loaded` `ra.finding` `ra.alarm`)と業務のストアのインシデントだけ。
出すのはファイル名・件数・検査の名前・ID だけ。API が起きた後の分だけを出す(画面に出すのは「いま」)。

最初に流れ図を1行、`after` があればその続き(API は直近 2,000 件を持つ。それより古ければ今から)、あとは出来事が来るたびに1行。
流れ図は2秒ごとに混ぜる(つながりの生存確認も兼ねる)。

出来事:
```
{"type":"event","seq":1234,"t":"2026-12-16T10:00:03.200Z","stage":"arrived","file":"USG_..._000341.csv","count":null}
```
| stage | 欄 | いつ |
|---|---|---|
| `arrived` | `file` | 取り込みがファイルの先頭の印(`ra.file` HEADER)を出した。`t` はファイルが inbox に置かれた時刻 |
| `masked` | `file`, `count`(読んだデータ行), `rejected`(はじいた行) | ファイルの終わりの印(TRAILER)。はじいた行を2秒待ってから出す |
| `stored` | `file`, `count`, `expected`(= count − rejected) | `ra.loaded` の合計が `expected` に届いた。足りないまま止まったファイルは出さず、流れ図の `stored` の待ちに残る(`oldest_wait_s` が伸びる)。「足りない」とは言わない: loader は4つで区画を分けて読み、区画ごとに進み方が違うので、待つ時間でも、後のファイルが先に入り終えたことでも、取りこぼしとは決められない。API が起きたときにファイルの途中だったものは、起きる前の分を数えていないので、待ちに入れない |
| `detected` | `control`, `count`, `file`(ファイル由来でなければ null) | 新しい検知(`ra.finding` の status open)を1秒ごとに、検査とファイルでまとめる |
| `alarm` | `alarm_id`, `control`, `state`(`opened`/`cleared`) | アラームが開いた最初の1回と、消えた1回 |
| `incident` | `incident_id`, `title` | 初めて見るインシデント |

流れ図:
```
{"type":"summary","t":"…","stages":{"arrived":{"per_min":240,"waiting":0,"oldest_wait_s":0},"masked":{…},…}}
```
`per_min` は直近1分の数(`detected` は検知の数、ほかは出来事の数)。`arrived`・`masked`・`stored` には `rows_per_min`(直近1分の行数)もある。
`arrived` の行は、送り手がファイルの終わりの印に書いた件数(`declared_count`。届いた時点では分からないので、終わりの印で数える)、
`masked` の行は実際に読めた行(はじいた行を含む)、`stored` はストアに入った行。`arrived` と `masked` の差が、送ったはずで届かなかった行。
`per_min` と `rows_per_min` は API が起きてからの分なので、起こし直した直後の1分は少なく出る。

`open` はいま解決していない数で、誰が開いても、API を起こし直しても同じ数(業務のストアから5秒ごとに数える)。
`{"findings":…,"alarms":…,"incidents":…}`。incidents は open と confirmed(`/ops/metrics` の incidents_open と同じ)、
alarms は開いているアラーム、findings は開いているアラームに入っている検知(アラームの count。検査が解決した検知は引かれる)。`waiting` と `oldest_wait_s` は、前の段まで来てこの段にまだ来ていない
ファイルの数と、そのうち最も古いものの待ち秒数(`masked` と `stored` だけ。ほかは 0)。

取り込みはチェックポイント(10 秒)ごと、検査は(60 秒)ごとに結果を確定させるので、`arrived`・`masked` は 10 秒ごと、
`detected`・`alarm`・`incident` は 60 秒ごとに塊で届く。
