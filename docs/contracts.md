# 部品どうしの取り決め

この文書は、部品の境目で受け渡すものを決める。実装はこの文書に従う。変えるときは、先にこの文書を直す。

## 1. 全体

```
事業者側(代役: simulator/)
  ├─ Kafka op.*  ……… 平文。事業者の持ち物
  ├─ landing/ ………… 平文のファイル(加入者台帳、苦情、タリフ PDF、参照表)
  └─ OCS の代役 ……… 残高、料金設定、補償の受け口

平文を扱う場所(clear zone)
  ├─ pipeline/intake(Flink) …… op.* → マスク → ra.*
  ├─ racopilot.docintake ………… landing/ → 保管庫、ra.tariff、文書の検索
  ├─ racopilot.vault ……………… トークン ↔ 平文。解除はここだけ
  └─ racopilot.executor ………… 承認済みの是正を OCS に送る

マスク済みだけが流れる場所
  ├─ Kafka ra.*
  ├─ pipeline/checks(Flink) …… 到着時の検査 → ra.finding、ra.alarm
  ├─ racopilot.loader …………… ra.* → 分析用の置き場
  ├─ racopilot.detector ………… 順位表、場所の特定、アラームをまとめる、影響
  ├─ racopilot.api ……………… 画面と copilot の API
  └─ console/ ………………… 画面
```

言語: `pipeline/` は Java 17 + Flink 2.3。`simulator/` と `services/` は Python 3.12。`console/` は TypeScript。

## 2. 動かし方は2つ

| | コンテナ(提出物の本体) | この PC(コンテナなし) |
|---|---|---|
| Kafka | コンテナ | JVM で直接起動 |
| Flink | コンテナ(管理役1、処理役1) | 同じジョブを1つの JVM に埋め込んで起動 |
| 分析用の置き場 | ClickHouse | DuckDB(代役) |
| 業務の置き場 | PostgreSQL | pgserver(PostgreSQL の実体) |
| 意味の検索 | Qdrant | qdrant-client のローカルモード |

違いは設定(環境変数)だけで吸収する。分析用の置き場だけは SQL の方言が違うので、`AnalyticsStore` の実装を2つ持つ。

環境変数:

| 名前 | 例 |
|---|---|
| `KAFKA_BOOTSTRAP` | `localhost:9092` |
| `PG_DSN` | `postgresql://ra:…@localhost:5432/ra` |
| `VAULT_PG_DSN` | 保管庫専用の PostgreSQL |
| `ANALYTICS_URL` | `clickhouse://host:8123/ra` または `duckdb:///path/ra.duckdb` |
| `QDRANT_URL` | `http://qdrant:6333` または `local:///path` |
| `MASK_KEY_FILE` | マスク用の鍵ファイル(clear zone のみ) |
| `VAULT_KEY_FILE` | 保管庫の暗号鍵ファイル(vault のみ) |
| `VAULT_URL` | 保管庫のサービスの URL(公開 API がマスクの解除に使う。あれば API は `VAULT_PG_DSN` と `VAULT_KEY_FILE` を持たない) |
| `VAULT_SERVICE_TOKEN_FILE` | 保管庫のサービス用の資格情報のファイル(公開 API と vault) |
| `JWT_KEY_FILE` | API の署名鍵 |
| `LANDING_DIR` | `data/landing` |
| `REF_DIR` | 参照表の場所(`number_series.csv`、`cells.csv`) |
| `ANTHROPIC_API_KEY` | 無ければ copilot は縮退モード |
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

### 4.1 Kafka `op.*`

値は1行の文字列。キーはファイル名(ファイルの中の順序を保つため)。ヘッダ `line_no`(1始まり)。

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
- `complaints/*.txt` `*.eml`: 先頭にヘッダ行(`complaint_id:` `msisdn:` `received_at:` `channel:` `circle:` `plan:`)、空行のあとに本文
- `tariffs/*.pdf`: タリフ文書。1ファイルが1つの版
- `ref/number_series.csv` `ref/cells.csv` `ref/network_elements.csv`

### 4.3 OCS の代役(HTTP)

- `GET /balances/{msisdn}`
- `POST /credits` `{idempotency_key, msisdn, amount, reason}` → 同じキーは同じ結果を返す
- `POST /credits/{id}/reverse`
- `GET /tariff-config/{tariff_id}` / `POST /tariff-config/{tariff_id}/rollback` `{to_version}`
- `POST /settlement-holds` `{partner_id, usage_date}`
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
`source_file, stream("usage.csv"|"usage.fw"|"settlement"), ne_token(null 可), partner_id(null 可), file_seq(null 可), kind("HEADER"|"TRAILER"), declared_count(null 可), arrived_count(null 可), arrived_at`

**`ra.log`**(キー `ne_token`)
`ts, ne_token, net_token, level, component, event, attrs{…}, message(マスク済み), arrived_at`
`attrs.file` と `attrs.record` は、ID かファイル名の形で、識別子の形(電話番号などの数字だけの並び、IP、ホスト名、セル ID)でなければそのまま。そうでなければ3章の自由文の規則でトークンにし、それでも識別子に見えれば `[REMOVED]`。 種類の決まった属性は、ほかの規則より先に鍵の名前でトークンにする: 名前に `msisdn` を含む鍵 → MSISDN のトークン、`imsi` / `imei` を含む鍵 → それぞれのトークン、`cell` を含む鍵(`cell_id` `target_cell` など)→ `CELL_…`(あわせて `attrs.cell_cluster` を足す)、`account` / `acct` を含む鍵 → `ACC_…`。それ以外の属性の値と、本文に同じ値が書かれている箇所は、3章の自由文の規則で消す。

**`ra.settlement`**(キー `partner_id`)
`partner_id, usage_date, service, rating_group, record_count, settled_amount, source_file, line_no, arrived_at`

**`ra.reject`**(キーは入力の種類)
`source, source_file, line_no, reason, arrived_at`。行の中身は載せない。

**`eval.label`**(キー `record_id`)`record_id, gt_incident_id`。評価だけが読む。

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
alarm_id, side("definite"|"degree"), control, dims{…}, bucket_start,
count, amount_over, amount_under, subscribers(概数), first_event_time, last_event_time,
first_detected_at, updated_at, status("open"|"cleared"), sample_refs[5件まで],
degree{measure, now, usual_median, usual_min, usual_max, share, path[{column,value}], direction("drop"|"rise"), observations, estimate{…}}(degree のときだけ)
```
確定側の `alarm_id` は `control + dims + bucket_start(1時間)` のハッシュ。同じ場所・同じ時間帯の finding は1つのアラームに足し込む。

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

きっかけは利用記録の到着。`detector` が分析用の置き場に問い合わせる。

- **いま**: 届いた中で最も新しい `start_time` を T として、(T−1時間, T]。
- **ふだん**: 過去の各日の同じ時刻帯。中央値、最小、最大。
- **測るもの**: 件数、量、金額、遅れ(`arrived_at − start_time`)。
- **切るカラム**: `service` `rating_group` `circle` `cell_cluster` `tariff_id` `ne_token` `partner_id` `format`。この一覧は設定で、増やせる。
- **順位表**: カラムの値ごとに `差 = いま − ふだんの中央値`。差の絶対値の大きい順。線は引かない。`share` は、その値の差の絶対値が、同じカラムの値の差の絶対値の合計に占める割合(0〜1。同じカラムの中で足すと 1。増減が打ち消し合っても 100% を超えない。向きは差の符号で見る)。
- **場所の特定**: 1カラムで切り、「その値を除くと残りがふだんの範囲に戻る」値に絞る。絞った中で別のカラムについて繰り返す。そういう値がなくなったら止める。
- **アラーム**: 特定した場所が、その場所自身の過去の範囲(最小〜最大)の外にあり、かつ、その外れ方が偶然では説明がつかないとき `control = VOLUME_SHIFT` で出す。「偶然では説明がつかない」は、その場所の過去から見て同じかそれ以上の外れ方が偶然に起きる確率 P に、調べた場所の数 × 過去の期間に入る評価の回数を掛けた数が 1 に満たないこと(過去と同じ長さの期間、同じ数の場所を見続けても、偶然では1回も起きないはずの外れ方)。件数が少ない場所は P が小さくならないので出ない。件数の下限のような、人が合わせる数は置かない。遅れは、ふだんより遅いときだけ出す。
- **アラームの単位**: 確定側と同じく、測るもの × 場所 × 1時間の区切りで1件(`bucket_start` が区切り)。同じ区切りを評価し直したら同じアラームを書き換え、特定されなくなったら `cleared` にする(遅れて届いた記録で埋まった)。`observations` は、同じ測るもの・同じ場所が何区切り続けて特定されているか。件数が減った場所は `degree.estimate{missing_records, missing_amount, subscribers}` に、その区切りの「ふだん − いま」を載せる。
- **評価する時間帯**: いまの時間帯のほか、記録が届いた過去の区切りと、その区切りを過去として比べている後の日の同じ時刻の区切り、前回の評価から通り過ぎた区切り。記録がどんな順で届いても、届き終われば同じアラームになる。
- **アラームの続き**: 隣の区切り(直前・直後)でアラームになっている場所は、その場所が自分の過去の範囲の外にある間、続きとしてアラームにする(場所を探し直すのではないので、探すときの掛け算は要らない)。ずれの始まりと終わりの区切りを拾うため。
- **インシデントの状態**: インシデントの件数、題、影響、原因の順位は、開いているアラームだけから作る。開いているアラームが無くなった `open` のインシデントは `cleared` にする(行とアラームの履歴は残る。一覧の「開いている」からは外れる)。そのとき題・影響・原因は「開いているアラームなし」を表す値に書き換え、消える前の姿は `last_open{title, alarm_count, impact, causes, cleared_at}` に残す。同じアラームがまた開けば `open` に戻る。
- **影響を1回だけ数える**: 精算の行(相手先 × 日 × サービス × rating_group)の finding と、その行に入る記録1件ずつの finding は同じお金を指すので、記録1件ずつの finding をそのまま数え(`measured`)、行の差額からは同じ行の記録の finding の合計を引いた残りだけを足す。残りは届いていない記録の分で、数えられないので見積もり(`estimated: true`、`estimate.lines`)として出す。
- **検知までの時間**: `incident.first_arrival_at`(finding が指す記録のうち最も早く届いたものの `arrived_at`)から `incident.opened_at`(最初のアラームを検知した時刻)まで。
- **検知を呼ぶとき**: loader が届いている分を取り込み終えたとき(たまった分を取り込んでいる途中では呼ばない)。

## 6. 置き場

- 業務の置き場: `store/postgres/schema.sql`
- 保管庫: `store/postgres/vault.sql`
- 分析用の置き場: `store/analytics/clickhouse.sql` と `store/analytics/duckdb.sql`。表は `usage` `recharge` `finding` `file_event` `settlement_line` `log_event`。列は 5 章の記録と同じ。`record_id` などの ID で重複を除く(同じ記録が2回届いても1件)。

## 7. 役割と権限

| 役割 | できること |
|---|---|
| `ra_analyst` | インシデント、順位表、影響、検索、是正の提案 |
| `care_agent` | 自分の circle の加入者の請求説明、単発の補償の提案 |
| `partner_agent` `retail_agent` | 自分の経路のチャージ状況だけ。通話履歴と位置は不可 |
| `fraud_investigator` | 上に加えて不正調査のメモ |
| `approver_ops` | 是正の承認(1人目) |
| `approver_finance` | 一括の補償、料金の巻き戻しの承認(2人目) |
| `security_admin` | 監査記録の閲覧、役割の付け外し |
| `unmask` 権限 | 役割とは別に付ける。解除は毎回、監査記録に残る |

- 提案した本人は承認できない。
- 一括の補償と料金の巻き戻しは、`approver_ops` と `approver_finance` の2人が要る。
- 役割を外したら、開いているセッションも次のリクエストから拒否する(リクエストごとに業務の置き場で確かめる)。
- 拒否はすべて監査記録に残す。

## 8. API(`racopilot.api`)

すべて `/api/v1`。JSON。書き込みは `Idempotency-Key` ヘッダが必須。入力は型と範囲を検証する。

| | |
|---|---|
| `POST /auth/login` `POST /auth/logout` `GET /me` | |
| `GET /incidents` `GET /incidents/{id}` | 原因の順位、根拠、影響、アラーム |
| `GET /ranking` | 順位表(いま) |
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
