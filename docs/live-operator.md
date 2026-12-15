# 通信会社の代わり(デモの間ずっと記録を送り続けるもの)

2026-12-14(Rust と Container Apps に移したのは同じ日の夜)。ライブデモの最中も、本物の通信会社から記録が届き続けている状態を作るためのコンポーネント。
本番には無い(本番では、ここが本物の通信会社になる)。

## 何をするか

過去14日と、その**続き**を作る送り手。本体は Rust の `opsim-engine`(`simulator/engine/`)。1回だけ作るもの(世界、
インシデントの段取り、タリフの PDF、苦情、正解の表)は Python の `opsim.generate` が受け持つ。

**過去と「いま」は1本の流れ**(2026-12-14 に本人が決めた)。過去14日は、この送り手を偽の時計で14日ぶん回して作る。
同じ仕組み、同じ量(`peak_rate`。`world.json` と manifest に残る)、同じ1日の波なので、程度側が「前の日・前の週の同じ時刻」と
比べても、量の桁がそろう。送り手は過去14日の終わりの状態(`live_state.json` と `live_state.bin`)から始め、その時刻
(2026-12-14 00:00 UTC)から「いま」までを待たずに埋めてから、壁時計で進む。埋めた分の届いた時刻は、それぞれの本来の時刻
にする(ファイルの時刻、Kafka の記録の時刻)。止めていた間も、起こし直すと同じように埋める。

届け方は本物の通信会社に合わせる(`docs/contracts.md` 4.0。2026-12-14 に本人が「ファイルの仮説」に決めた)。
事業者側(送り手)は Azure Container Apps、受ける側は VM。データはどれも受ける側の入り口を通る。

| もの | 届き方 |
|---|---|
| 利用記録 | 装置ごとに開いたファイルに入れ、区切り(データのゲートウェイは10分、音声・SMS・ローミングは60分)が終わるか、1ファイルの上限(`file_records`)になったら閉じる。区切りで閉じたファイルは 20〜90 秒後に、受ける側の SFTP の受け口(`inbox/usage/<装置>/`)に置く(隠した名前で書いてから付け替える。付け替えた時が届いた時)。collector が拾って `op.*` に入れる。連番と record_id は装置ごとに、過去14日の続きから通しで振る |
| チャージ | 残高が足りなくなる利用の少し前に入る。それとは別に、習慣のチャージ(加入者1人あたり1日 0.05 回。課題文の 5,000 万人で1日 400 万件に合わせた比)。1件ずつ Kafka の `op.recharge` に流す |
| ログ | ファイルを閉じた記録(`FILE_CLOSE`)、料金設定の版が変わった記録(`TARIFF_RELEASE`)、相手先との同期(6時間ごと)、ふだんの雑音(心拍、資格情報の混ざった行など。利用の 3%)。1件ずつ `op.log` に流す |
| 精算 | 相手先ごと・利用日ごとに、相手先が数えた件数と金額を、翌日 02:00 UTC に1ファイル、受け口(`inbox/settlement/`)に置く |
| 台帳・参照表・タリフの文書・苦情 | 過去14日を作る時に、SFTP の `landing/` に置く(受ける側の docintake が取り込む) |
| OCS の代役の初期状態、評価用の正解 | 同じく SFTP の `generated/` に置く |

- **量**: 設定は「週でいちばん多い時間の毎秒の件数」(`PEAK_RATE`)。1日の波はミラノの集計(`data/derived/milano_pattern.json`)に合わせる。加入者の住むクラスタと種類(音声・SMS・データ)ごとに、週の中の時間(インド時間)の活動量に比例させる。インド時間の夜中は山の 2 割ほど、平均は山の 6 割ほど。
- **加入者**: 公開データから作った 7,043 人を「型」にし、番号から計算で広げる(`SUBSCRIBERS`。本番は 5,000 万人)。1 人ずつ持つのは残高と最後に使った時刻(8 バイトずつ)だけ。写しの番号、IMSI、IMEI、氏名、住所などは番号から作る(`simulator/engine/src/world.rs` の `Population`。番号帯は使っていない先頭4桁から足し、`number_series.csv` に載せる)。
- **装置**: 中継の装置は `REPLICAS` 台ずつ(写しは `med-gw-01-r1` のような名前)。過去づくりは、この数に分けて並べる(受け持ち s は写しの番号 `k % S == s` の加入者と、`r % S == s` の装置)。偽の時計の 10 分ごとにそろえて進め、精算は全員分を足してから置く。生きた送り手は 1 つで全部を受け持つ。
- **料金**: 生きた送り手は OCS の代役の「いま有効な版」で計算する(10秒ごとに読み直す)。過去づくりは版の履歴(OCS の初期状態と同じもの)で時刻ごとに替える。タリフ文書と違えば、その記録は取りすぎ。過去14日のインシデント1の悪い版は、巻き戻されるまで効き続ける(印は `INC-GT-1`)。
- **残高**: 加入者ごとに、過去14日の終わりの残高から続ける。残高の連続(`BALANCE_CONTINUITY` の式)は過去14日からつながる。
- **ふだんの姿(本番らしさ)**。障害を起こしていない時も、現場で毎日起きることを混ぜる(試験に有利なきれいさを作らない):
  - 残高が足りないとき、半分の人は使う前にチャージする。残りの人は残高の分だけ使えて(1単位も買えなければ使えずに、記録は無い)、
    しばらく使わない(中央値6時間、長いと何日も。小さい世界では人ごとの濃さで割って、休む時間の割合をそろえる)。
    使えなかった利用は別の人に回し、毎秒の件数はそろえる。チャージはその人のふだんの額面(79〜299 ルピーが中心)。
  - 型の 3% はたくさん使う人で、データの1回の量が中央値で 25 倍、上限 10 倍(数十 GB)。不正の大きな記録と量が重なる。
  - SMS は続けて送られる(1通のあとに 45% で次が続き、5〜90 秒あと。最大 5 通)。同じ人の記録は1秒以上ずらすだけ。
  - ファイルの 3% は転送が詰まって遅れる(中央値5分、最大2時間)。転送は並べて走るので、遅れたファイルは後のファイルを
    止めず、届く順番が入れ替わる。0.2% のファイルは、同じ名前・同じ中身でもう一度届く(受け取りの確認が返らなかった再送)。
  - 交換機・SMSC・ゲートウェイの時計は、多くは ±2 秒、15% は ±60 秒ずれたまま(記録の時刻、ファイルの作成時刻、ログに乗る。
    課金・設定・ローミングの中継は合っている)。ずれは正解として manifest の `clock_skew_s` に残す。
  - 0.02% の行は壊れている(途中で切れる、番号が空、量が数でない、時刻の形が違う。障害の記録には混ぜない)。
  - 精算の額は、相手先の通貨からの換算と端数で、相手先・日ごとに ±0.4% ずれる(件数は合う)。
  - 本番の人数では、セルも人数に合わせて増やす(1セルあたり約 1,250 人、最大 100 倍。名前は元の名前 + 2桁で、参照表
    `cells.csv` にも載せる)。同じ人はいつも同じセルの写しを使う。
- **状態**(連番、残高、精算の途中、起こしている障害、どこまで作ったか)は、状態の共有(`/state` の `state.json` と `state.bin`)に10秒ごとに書く。起こし直すと、続きから作る。状態が無ければ、過去14日の終わりから始める。
- **速さ**: 手元の 4 コアで、加入者 5,000 万人・装置 4 台ずつ・山で毎秒 2 万件の 10 分ぶん(828 万件)を 6.7 秒で作った(毎秒約 124 万件。ファイルを書く分込み)。本番の山の約 60 倍。台帳(5,000 万行、11GB)を書くのは別に 105 秒。本番の量の過去14日は約 210 億件・利用ファイルだけで約 3TB になるので、手元に貯めずに受ける側へ直接届け、受ける側の速さに合わせる。

過去14日のインシデントは、決まった時刻に起きた送り手の障害として作ってある(`simulator/src/opsim/incidents.py`)。
2〜5(中継の欠落、二重課金、相手先、不正)は期間の中で終わっている(続きでは起きない)。1(料金設定の悪い版)は
OCS に残っている限り続く。デモでは、下の障害のコマンドで、いま起こす。

## 作り直しと起こし方(`deploy/azure/rebuild.sh`、`deploy/azure/sender-aca.sh`)

```bash
deploy/azure/sender-aca.sh build <git の参照>       # イメージ opsim-simulator:<短い SHA> を作る(Container Apps のジョブ)
PEAK_RATE=50 deploy/azure/rebuild.sh <タグ>          # 受ける側を空にして、過去14日から作り直す(本人の許可を得てから)
deploy/azure/sender-aca.sh logs                      # 送り手の様子(60秒ごとに1行)
deploy/azure/sender-aca.sh down | up <タグ>          # 止める・起こす(止めている間は費用が出ない)
```

`rebuild.sh` の段取り: 流し始めるのに要るのは、受ける側が動いていること・参照表・料金表・送り手の設定だけ(どれも小さい)。
加入者台帳(本番の人数で 5,000 万行・11GB)は検査の流れが使わないので、流し始めた後に裏で入れる。
送り手を止め、**同時に**受ける側を空にして起こす・ジョブで模擬データの元(送り手の設定・台帳・参照表・タリフの文書)を作る →
参照表とタリフの文書を `landing/` に置き、受ける側の seed と docintake(料金表だけ。`DOCINTAKE_PARTS=tariffs`)→
**同時に**ジョブで過去14日を作って受け口と Kafka に直接届ける(受け口に溜まった利用ファイルが `MAX_BACKLOG` を超えたら待つ)・
台帳を置いて docintake(台帳だけ。並列に、まとめて入れる)→ ジョブで苦情・正解・OCS の初期状態を作って置く →
受ける側の docintake(苦情。台帳の氏名を使うので台帳の後)と OCS の代役の起こし直し → 送り手を過去の終わりから起こす。

## 手元で動かす(受ける側を手元の compose で起こしたとき)

手元でも、上と同じ段取りで、同じ入り口に届ける。Azure と違うのは次の2つだけ。新しい compose の重ね書きや、
入力を作る別の道具は作らない。

- 送り手はイメージにしない。ビルド済みのバイナリ `simulator/engine/target/release/opsim-engine`(`dev/setup.sh` が作る)を
  そのまま動かす。`opsim.generate` もこれを呼ぶ。
- SFTP は通らない。利用記録と精算は collector が読むディレクトリ `data/runtime/inbox` に直接置く。Kafka は `127.0.0.1:29092`、
  OCS の代役は `127.0.0.1:8090`(compose は `VNET_IP` が無ければ 127.0.0.1 に開く。設定は要らない)。

リポジトリの直下で:

```bash
export DEV_NOFILE=$(ulimit -Hn)
C="docker compose -f deploy/compose.yaml -f dev/compose.test.yaml"   # VM と同じ構成。違うのは ClickHouse の開けるファイル数だけ
dev/images.sh                                              # 0. 受ける側のイメージ(コンテナを作るときに dev/setup.sh が済ませる。コードを変えたら作り直す)
mkdir -p data/runtime/inbox data/runtime/rejected && $C up -d --wait               # 受ける側を起こす
G="uv run --directory simulator python -m opsim.generate --seed 7"
Q=""                                                       # 量。本番は "--subscribers 50000000 --replicas 4 --file-records 5000 --peak-rate 20000"

$G $Q --phase prepare                                      # 1. 世界・台帳・参照表・タリフの文書(data/generated、data/landing)
$C --profile jobs run --rm seed && $C --profile jobs run --rm -e DOCINTAKE_PARTS=tariffs docintake   # 2. 料金表を先に(料金の検査が要る)
$C --profile jobs run --rm -e DOCINTAKE_PARTS=subscribers docintake &           #    台帳は裏で(検査の流れは使わない)
$G $Q --phase history --inbox data/runtime/inbox --kafka 127.0.0.1:29092 --max-backlog 2000
                                                           # 3. 過去の期間を、受ける側の速さに合わせて届ける
$G $Q --phase finish                                       # 4. 苦情・正解・OCS の初期状態
$C --profile jobs run --rm docintake                       # 5. 苦情を取り込み、OCS の代役を新しい初期状態で起こし直す
$C rm -sf ocs && docker volume rm -f racopilot_ocs && $C up -d ocs
simulator/engine/target/release/opsim-engine live --world data/generated/world.json --init data/generated \
  --state data/runtime/live --inbox data/runtime/inbox --kafka 127.0.0.1:29092 --ocs http://127.0.0.1:8090
                                                           # 6. 続きを「いま」で(障害は opsim.inject。--state の既定が同じ場所)
```

- **受ける側がどこまで受けられるかを測るとき**は、1〜3 だけでよい。3 は受け口に溜まった利用ファイルが `--max-backlog` を
  超えると待つので、送り手は受ける側の速さで進む。量を本番(`Q`)にすれば、加入者の数と1人あたりの濃さも本番どおりになる。
  本番の量の過去14日(約 210 億件)は手元では流し切れないので、測れたら止める(Ctrl-C。利用ファイルは隠した名前
  `.*.part` で書いてから付け替えるので、半端なファイルは collector に拾われない)。
- **過去から「いま」まで通すとき**は、流し切れる量で(`Q` は空。山で毎秒 50 件、加入者 7,043 人)。
- 0 の前に `dev/up.sh` のテスト用の PostgreSQL・ClickHouse が動いていたら止める(同じポートを開ける)。OCS の代役は 5 までは
  初期状態が無いので起き直しを繰り返すが、5 で起こし直せば動く。
- 作り直す前は、受ける側を空にする(`rebuild.sh` の 1 と同じ: compose の volume と `data/runtime`)。前の世界の続きが混ざる。
- 受ける側を通さずに送り手だけ試すとき: `--phase` を付けずに流すと `data/generated` にデータセットとして書く。
  `live` は `--dry-run <ファイル>` で Kafka なし、`--clock-start <エポック秒> --speed <倍率>` で時計を進められる(`simulator/tests/test_live.py`)。

## 障害を起こす(デモ中に1コマンドで)

```bash
I="deploy/azure/sender-aca.sh inject"
$I start GT5                         # 0円の不正。種類か、下の場面の名前で起こす
$I start drop --element med-gw-02 --minutes 20    # --minutes で、その分だけ続けて自動で止める
$I list                              # 起こしたものと、いまの状態・数
$I stop INJ-0003                     # 止める(all で全部)
$I report                            # 起こしてから何分で見つかったか
```

指示は送り手の状態の共有(`/state/injections.json`)に書く(短いジョブが `opsim.inject` を流す。返ってくるまで 1 分ほど)。
送り手は1秒ごとに指示を読み、何に当たったか(装置、タリフ、相手先、回線の数)を `status.json` に書く。起こした時刻は
送り手が当てた時刻なので、ジョブの待ち時間は「何分で見つかったか」に入らない。

### 種類

| 種類 | 起きること | ラベル(`gt_incident_id`) | 主な値(既定) |
|---|---|---|---|
| `tariff` | OCS に、文書より高い単価の版を出す。以後の記録は取りすぎ。止めると前の版に戻す。人が是正で巻き戻しても、送り手はそれを見て止まったことにする | 取りすぎの記録 | `--tariff`(加入者がいちばん多い、いま正しいタリフ)`--rating-group`(roam-data)`--factor`(3) |
| `drop` | 装置が記録を落とす。ファイルごと消えることもある(連番だけ進み、`COLLECT_TIMEOUT` のログ) | なし(届かないので付けようがない) | `--element`(4サークルのゲートウェイ)`--fraction`(0.9)`--lost-files`(0.1)`--stage`(both) |
| `duplicate` | 収集のやり直しで、直近のファイル(`--lookback-minutes`、60分)と、止めるまでに閉じるファイルが、新しい連番と record_id でもう一度届く。残高からも2回引かれる | 写しの記録 | `--element`(音声の装置1台とゲートウェイ1台) |
| `partner-gap` | 相手先との同期が止まり、そのローミングは未課金で届く(7割に `RATING_ERROR`)。一部は届かず、翌日の精算と合わない | 未課金の記録 | `--partner`(いちばん多い相手先)`--missing`(0.15)`--no-unrated` |
| `fraud` | クラスタの回線が zr-social を1回あたり数 GB 流す。zero-rated でないタリフの回線も 0 円 | 不正の記録 | `--cluster`(C-118)`--lines`(8。うち5は zero-rated でないタリフ)`--per-hour`(12) |
| `delay` | 装置のファイルが遅れて届く(作られた時刻は元のまま) | なし | `--element` `--minutes-late`(30) |
| `stall` | 装置のファイルが届かなくなる。止めると溜まっていた分がまとめて届く | なし | `--element`(`all` で全部) |
| `surge` | 量が何倍かになる | 増えた分 | `--element` `--service` `--circle` `--factor`(3) |
| `decline` | 量がゆっくり減る(1時間ごとに `--per-hour` ずつ) | なし | `--element` `--service` `--circle` `--per-hour`(0.05) |

`drop --stage`: `both` は中継の入出の差と、ファイルの件数の差の両方が出る(過去14日のインシデント2と同じ)。
`mediation` は中継の出口で落ちる(入出の差だけ。ファイルの締めの行は出た件数)。`transit` は運ぶ途中で落ちる
(件数の差だけ。中継のログは全部出したと言う)。

### 場面の名前(`docs/arrival-scenarios.md`)

| 名前 | 起こすもの | 見える所 |
|---|---|---|
| GT1〜GT5 | `tariff` `drop` `duplicate` `partner-gap` `fraud`(過去14日のインシデント1〜5と同じ種類) | 確定側 |
| C1 | `drop --fraction 0 --lost-files 0.5`(ファイルが丸ごと消える) | `FILE_SEQUENCE_GAP` |
| C2 | `drop --stage transit --fraction 0.3` | `FILE_COUNT_MISMATCH` |
| C3 | `drop --stage mediation --fraction 0.3` | `MEDIATION_IN_OUT_DIFF` |
| C4 | `partner-gap --no-unrated --missing 0.02`(少しずつ届かない) | 翌日 02:00 の `SETTLEMENT_MISMATCH` |
| D1 | (ふだんの姿。起こすものはない。装置ごとに区切りの長さと届く時刻が違う) | |
| D2 | `delay --minutes-late 30` | 程度側(届くまでの時間) |
| D3 | `stall`(1台) | 程度側(件数・ファイル数) |
| D4 | `stall --element all` | 程度側(全体が 0) |
| D5 | `surge --factor 3` | 程度側(前の週の同じ曜日と比べた量) |
| D6 | `decline --per-hour 0.05` | 程度側(幅を1日にして見る) |
| D7 | `stall` を 60 分で自動で止める(溜まっていた分がまとめて届く) | 程度側(作られてから届くまで) |
| D8 | `delay --minutes-late 90`(判断の済んだ時間帯に後から届く) | 程度側(見直すと変わる) |

## 評価専用のトピック `eval.label`

検知の側は読まない(`pipeline/README.md`)。送り手が書くのは次の3つ。記録1件ごとのラベルは、これまで通り取り込みが書く。

| いつ | キー | 値 |
|---|---|---|
| 起こした | 障害の ID | `{"injection_id","event":"start","kind","at","params","targets"}` |
| 当たったファイル | ファイル名 | `{"injection_id","event":"file","source_file"}`。欠落・二重のファイル、消えたファイルの次のファイル(連番の飛びが見える所)、未課金や届かない分を含む精算ファイル |
| 止めた | 障害の ID | `{"injection_id","event":"stop","kind","at","counts","rolled_back_by_system"}`。`counts` はラベルを付けた件数、届かなかった件数、取りすぎ・取り漏れの額、当たったファイルの数 |

加入者の番号は書かない(平文の識別子を下流に出さないため。回線の数だけ書く)。

### 何分で見つかったか(`opsim.inject report`)

`eval.label` と `ra.finding` を頭から読み、障害ごとに、いちばん早い finding とその時刻を出す。
当たったかどうかは、finding の `ref_id` が、その障害のラベルの付いた記録か、その障害が当たったファイルを指しているかで決める
(時刻が近いだけでは数えない)。程度側で見る障害(delay、stall、surge、decline)は確定側の検査に掛からないので、
「見つかっていない」になる。見張りのエージェントか人が見つけた時刻を控える。

## 量を変えて、受ける側を測る

受ける側(collector → Kafka → 取り込み → 検査 → ClickHouse)がどの量まで受け切れるかを測るのは、受ける側の担当
(ClickHouse のスレッド)。送り手は、言われた量を出す側(2026-12-14 に本人と決めた)。

```bash
deploy/azure/sender-aca.sh up <タグ> --peak-rate 2000    # 山で毎秒 2,000 件にして起こし直す(1日の波はそのまま)
deploy/azure/sender-aca.sh logs                          # records_per_s、behind_s を見る
deploy/azure/sender-aca.sh up <タグ>                     # 過去14日と同じ量に戻す
```

- 送り手の様子の1行: `records_per_s`(作った利用記録)、`messages_per_s`(Kafka に送ったチャージとログ)、`level`(いまの量の、
  山に対する割合)、`behind_s`(いまより何秒遅れて作っているか)、`errors`(Kafka に送れなかった数)。`behind_s` が増えなければ、
  送り手は言われた量を出せている。
- 連番と残高は続きのまま(量だけ変わる)。測った量が過去14日の量と違う間は、程度側の比べる相手と量の桁が合わない。
  デモの量が決まったら、その量で作り直す(`PEAK_RATE=… SUBSCRIBERS=50000000 REPLICAS=4 FILE_RECORDS=5000 rebuild.sh`)。
- 試しに量を上げた間の記録も、受ける側には本物の記録として残る。

## 決めたことと、残っていること

- 量の既定は、山で毎秒 50 件(1日に約 250 万件、過去14日で約 3,500 万件)。私(Claude)が置いた値で、本人は本番の量
  (山で毎秒 2 万件、加入者 5,000 万人)を求めている。本番の量の過去14日を受け切れるかは、受ける側の速さで決まる
  (ClickHouse のスレッドが測る)。
- 是正のクレジット(OCS の残高を足す)は、送り手の残高には入らない。クレジットの後、その加入者の次のチャージで
  `BALANCE_CONTINUITY` が鳴る(`docs/to-confirm.md`)。
- 1回だけ作るもの(世界、苦情、PDF、正解の表)は Python のまま。送り手が読む世界は `world.json` で受け渡す。
