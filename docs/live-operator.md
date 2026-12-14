# 通信会社の代わり(デモの間ずっと記録を送り続けるもの)

2026-12-14。ライブデモの最中も、本物の通信会社から記録が届き続けている状態を作るためのコンポーネント。
本番には無い(本番では、ここが本物の通信会社になる)。

## 何をするか

`opsim.generate` が作った過去14日(加入者、装置、料金表、相手先)の**続き**を、壁時計の「いま」の時刻で作り続ける
(`simulator/src/opsim/live.py`)。過去14日は `opsim.emit` で届ける。

**過去と「いま」は1本の流れ**(2026-12-14 に本人が決めた)。過去14日は、この送り手を偽の時計で14日ぶん回して作る
(`opsim.generate`)。同じ仕組み、同じ量(`--peak-rate`、manifest に残る)、同じ1日の波なので、程度側が「前の日・前の週の
同じ時刻」と比べても、量の桁がそろっている。送り手は、データセットの終わりの状態(`data/generated/live_state.json`)から
始め、その時刻(2026-12-14 00:00 UTC)から「いま」までを待たずに埋めてから、壁時計で進む。埋めた分の届いた時刻は、
それぞれの本来の時刻にする(ファイルの時刻、Kafka の記録の時刻)。止めていた間も、起こし直すと同じように埋める。

届け方は本物の通信会社に合わせる(`docs/contracts.md` 4.0。2026-12-14 に本人が「ファイルの仮説」に決めた)。
利用記録と精算はファイルで、受け取る側の inbox(`data/runtime/inbox/`。SFTP の inbox に当たる場所)に置く。
受け取る側の collector(`racopilot.collector`)がそれを拾って `op.*` に入れる。チャージとログは1件ずつ Kafka に流す。

| もの | 届き方 |
|---|---|
| 利用記録 | 装置ごとに開いたファイルに入れ、区切り(データのゲートウェイは10分、音声・SMS・ローミングは60分)が終わるか、200件になったら閉じる。区切りで閉じたファイルは 20〜90 秒後に inbox に置く(隠した名前で書いてから付け替える。付け替えた時が届いた時)。連番と record_id は装置ごとに、過去14日の続きから通しで振る |
| チャージ | 残高が足りなくなる利用の少し前に入る。それとは別に、習慣のチャージ(利用の 5%)。1件ずつ `op.recharge` に流す |
| ログ | ファイルを閉じた記録(`FILE_CLOSE`)、料金設定の版が変わった記録(`TARIFF_RELEASE`)、相手先との同期(6時間ごと)、ふだんの雑音(心拍、資格情報の混ざった行など。利用の 3%)。1件ずつ `op.log` に流す |
| 精算 | 相手先ごと・利用日ごとに、相手先が数えた件数と金額を、翌日 02:00 UTC に1ファイル、inbox に置く |

- **量**: 過去14日と同じ値(manifest の `peak_rate`)。1日の波はミラノの集計(`data/derived/milano_pattern.json`)に合わせる。加入者の住むクラスタと種類(音声・SMS・データ)ごとに、週の中の時間(インド時間)の活動量に比例させる。設定は「週でいちばん多い時間の毎秒の件数」(データセットを作る時の `--peak-rate`、既定 50)。インド時間の夜中は山の 2 割ほど、平均は山の 6 割ほど(既定で1日に約 250 万件)。
- **料金**: OCS の代役の「いま有効な版」で計算する(10秒ごとに読み直す)。タリフ文書と違えば、その記録は取りすぎ。過去14日のインシデント1(TRF-023)の悪い版は、巻き戻されるまで効き続ける(印は `INC-GT-1`)。
- **残高**: 加入者ごとに、OCS の初期残高(過去14日の終わりの残高)から続ける。残高の連続(`BALANCE_CONTINUITY` の式)は過去14日からつながる。
- **同じ人の利用は5秒以上あける**(過去14日と同じ決まり。重複課金の検査がふだんに鳴らないため)。使ったばかりの人に当たったら、同じクラスタ・同じ種類の別の人に替える(時刻はずらさない)。
- **状態**(連番、残高、精算の途中、起こしている障害、どこまで作ったか)は `data/runtime/live/` に10秒ごとに書く。
  起こし直すと、続きから作る(止まっていた間も埋める)。状態が無ければ、データセットの終わりから始める。

過去14日のインシデントは、決まった時刻に起きた送り手の障害として作ってある(`simulator/src/opsim/incidents.py`)。
2〜5(中継の欠落、二重課金、相手先、不正)は期間の中で終わっている(続きでは起きない)。1(料金設定の悪い版)は
OCS に残っている限り続く。デモでは、下の障害のコマンドで、いま起こす。

## 起こし方

```bash
# 最初の1回(過去14日を emit で流し終えてから)
docker compose -f deploy/compose.yaml --profile live up -d live
# 様子(10秒ごとに1行: 毎秒の件数、いまの量の山に対する割合、送った数、起きている障害)
docker compose -f deploy/compose.yaml logs -f live
```

- 一度起こすと、再デプロイ(`deploy/azure/vm-deploy.sh`)でも起こし直す(`data/runtime/live/state.json` があるかで決める)。
  送り手を別の VM に移した後は起こさない(下の「別の VM で送る」)。
- 過去14日を流し終える前に起こしてはいけない。いまの続きの連番が先に届き、過去の連番が後から届くため。
- 量を変えるなら、データセットを同じ `--peak-rate` で作り直す(送り手だけ変えると、過去と量が合わない)。

## 障害を起こす(デモ中に1コマンドで)

```bash
I="docker compose -f deploy/compose.yaml exec -T live python -m opsim.inject"
$I start GT5                         # 0円の不正。種類か、下の場面の名前で起こす
$I start drop --element med-gw-02 --minutes 20    # --minutes で、その分だけ続けて自動で止める
$I list                              # 起こしたものと、いまの状態・数
$I stop INJ-0003                     # 止める(all で全部)
$I report                            # 起こしてから何分で見つかったか
```

送り手は1秒ごとに指示を読む。起こすと、何に当たったか(装置、タリフ、相手先、回線の数)を返す。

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

## VM で確かめたこと(2026-12-14)

山で毎秒 50 件の設定で流し、5 種類を同時に起こした(13:08 UTC から 20〜40 分)。`opsim.inject report` の結果:

| 障害 | 最初に見つけた検査 | 起こしてから |
|---|---|---|
| tariff(TRF-027 の roam-data を 3 倍) | RATING_MISMATCH | 1.2 分 |
| drop(med-gw-03) | MEDIATION_IN_OUT_DIFF | 0.2 分 |
| duplicate(med-msc-01、med-gw-05) | DUPLICATE_CHARGE | 0.0 分(直近 30 分の読み直しが、起こしてすぐ届くため) |
| partner-gap(AREX1) | UNRATED_USAGE | 0.2 分 |
| fraud(C-118 の 8 回線) | INVALID_ZERO_RATING | 10.3 分(この時の送り手は、回線ごとの 1 回目が 10 分後まで出ない作りだった。直した) |

この時は、利用記録をまだ Kafka に直接入れていた。ファイルで届く形に替えた後は、ファイルが inbox に置かれ、
collector が拾って取り込みに渡すところまで確かめた(障害の検知の時間は、まだ測り直していない)。

## 別の VM で送る(`deploy/azure/sender-vm.sh`)

本番の量では、送り手が受ける側(example-vm)の CPU を奪わないよう、送り手を別の VM(capstone-sender、south India、
4 コア)に置く。届け方は本物と同じで、どれも VNet の中だけ(送り手の VM は公開 IP を持たない):

| 届けるもの | 経路 |
|---|---|
| 利用記録と精算のファイル | 受ける側の SFTP の受け口(compose の `sftp`、プライベート IP の 2222)の `inbox/` に置く。隠した名前で書き、ファイルの時刻を届いた時刻にしてから付け替える。collector が拾う |
| チャージとログ、`eval.label` | 受ける側の Kafka の VNET の口(プライベート IP の 29092) |
| 料金の版(読む・料金の誤りを起こす) | 受ける側の OCS の代役(プライベート IP の 8090) |

```bash
deploy/azure/sender-vm.sh create     # VM を作る(10分ほど)。SFTP の鍵は VM の上で作り、秘密鍵は出さない
deploy/azure/sender-vm.sh connect    # 受ける側の送り手を止め、その状態ごと送り手の VM に移して起こす
deploy/azure/sender-vm.sh logs       # 様子(60秒ごとに1行)
deploy/azure/sender-vm.sh inject start GT5      # 障害(opsim.inject の引数そのまま)。report も同じ
deploy/azure/sender-vm.sh stop | start
deploy/azure/sender-vm.sh delete     # 費用を止める(VM、ディスク、NIC、つなぎ、VNet、NSG)
```

- `connect` は、受ける側に SFTP の公開鍵(`data/runtime/sftp/authorized_keys`)を置く。鍵がある間、受ける側の
  `vm-deploy.sh` は送り手(`live`)を起こさず、SFTP の受け口を起こす(2か所で送ると、同じ記録が2回届く)。
- 受ける側を作り直す(`vm-rebuild-data.sh`)ときは、先に送り手を `stop` し、作り直した後に `connect` し直す
  (作り直しは SFTP の鍵も消す)。
- 送り手のプロセスの数は、装置の台数(manifest の `replicas`)。

## 量を変えて、受ける側を測る

受ける側(collector → Kafka → 取り込み → 検査 → ClickHouse)がどの量まで受け切れるかを測るのは、受ける側の担当
(ClickHouse のスレッド)。送り手は、言われた量を出す側。

```bash
deploy/azure/sender-vm.sh rate 2000      # 山で毎秒 2,000 件にして起こし直す(1日の波はそのまま。いまの量 = 山 × level)
deploy/azure/sender-vm.sh logs           # records_per_s、behind_s を見る
deploy/azure/sender-vm.sh rate default   # 過去14日と同じ量(manifest の peak_rate)に戻す
```

- 送り手の様子の1行: `records_per_s`(作った利用記録)、`messages_per_s`(Kafka に送ったチャージとログ)、
  `level`(いまの量の、山に対する割合)、`behind_s`(いまより何秒遅れて作っているか)、`errors`(Kafka に送れなかった数)。
  `behind_s` が数秒のまま増えなければ、送り手は言われた量を出せている。増え続けるなら、詰まっているのは送り手の側。
  そのときは、装置の台数(`REPLICAS`)を増やして過去14日を作り直し、送り手のプロセスを増やす。
- 連番と残高は続きのまま(量だけ変わる)。測った量が過去14日の量と違う間は、程度側の比べる相手と量の桁が合わない。
  デモの量が決まったら、その量で過去14日を作り直す(下)。
- 試しに量を上げた間の記録も、受ける側には本物の記録として残る。

### 本番の量で作り直す

```bash
# 受ける側の VM の上で(vmuser)。置き場・Kafka・PostgreSQL を消すので、本人の許可を得てから
PEAK_RATE=20000 SUBSCRIBERS=50000000 REPLICAS=4 FILE_RECORDS=5000 \
  setsid nohup bash deploy/azure/vm-rebuild-data.sh > ~/rebuild.log 2>&1 < /dev/null &
```

- 加入者は、公開データから作った 7,043 人を型にして、番号から計算で広げる(`simulator/src/opsim/population.py`)。
  1 人ずつのオブジェクトは持たない。台帳と OCS の残高は CSV に1行ずつ書く。
- 中継の装置は `REPLICAS` 台ずつ(写し r は `med-gw-01-r1` のような名前)。送り手のプロセス s は、写しの番号
  `k % S == s` の加入者と、`r % S == s` の装置を受け持つ。障害の始め・止め、OCS への書き込み、相手先との同期、
  精算の取りまとめはプロセス 0。ほかのプロセスはプロセス 0 の状態のファイルから障害を写す。
- 過去14日の大きさは量に比例する(山で毎秒 50 件で約 3,500 万件・5.9GB、作るのに 1 プロセスで約 15 分)。

## 決めたことと、残っていること

- 量の既定は、山で毎秒 50 件(1日に約 250 万件、過去14日で約 3,500 万件)。私(Claude)が置いた値。
  量を上げると、過去14日の大きさとディスク(Kafka の保持は14日)がその分増える。
- 是正のクレジット(OCS の残高を足す)は、送り手の残高には入らない。クレジットの後、その加入者の次のチャージで
  `BALANCE_CONTINUITY` が鳴る(`docs/to-confirm.md`)。
- 過去14日を同じ量で作り直した(2026-12-14)ので、程度側の比べる相手と量の桁がそろう。
