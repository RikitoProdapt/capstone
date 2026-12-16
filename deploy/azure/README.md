# Azure の操作

どのセッションからでも、次のツールで操作できる。どれも Azure の管理 API を HTTPS で呼ぶだけで、鍵や SSH は要らない
(クラウドのセッションからは HTTPS 以外の外向きの通信が通らないので、SSH では VM に届かない)。

| ツール | すること |
|---|---|
| `deploy/azure/arm.sh <METHOD> <パス> [本文]` | Azure の管理 API(ARM)を呼ぶ。`arm.sh token` でトークンだけを出す |
| `deploy/azure/run.sh [スクリプト]` | VM(`example-rg` / `example-vm`)の上でシェルスクリプトを root で実行し、出力を返す(Managed Run Command。ほかのスレッドと同時に実行できる。`AS_USER=vmuser` でその利用者として実行) |
| `deploy/azure/deploy.sh [コミット] [コンポーネント …]` | push 済みのコミットを VM にデプロイして作り直す(VM の上でロックを取り、再デプロイは同時に1つずつ) |
| `deploy/azure/rebuild.sh <イメージのタグ>` | VM の中身(volume、data/runtime、data/generated、data/landing)を空にし、事業者側(Container Apps)で過去の14日を作り直して受ける側の入り口(SFTP と Kafka)に届け、その続きの送り手を起こす。量は `PEAK_RATE` `SUBSCRIBERS` `REPLICAS` などで決める。**データを消すので、本人の許可を得てから** |
| `deploy/azure/fe-preview.sh` | 作業中の画面(console)をビルドして、確認用の置き場(ストレージ `examplefrontend` の静的サイト、https://examplefrontend.z00.web.core.windows.net/ )に載せる。VM には触らない。画面は画面の確かめ用の環境の API を呼ぶ(下の「画面の確かめ用の環境」)。確認用で、デモと提出は VM の画面を使う |
| `deploy/azure/ui-env.sh <サブコマンド>` | 画面の確かめ用の環境(`example-ui-vm`)を作る・載せる・固定のデータに戻す。下の「画面の確かめ用の環境」 |
| `deploy/azure/sender-aca.sh <サブコマンド>` | 送り手(通信会社の代わり、`opsim-engine`)を Azure Container Apps(環境 `opsim-env`、受ける側の VNet の中)で動かす。作る(`create`)・イメージを作る(`build`。ACR Tasks は無料試用で使えないので Container Apps のジョブで作る)・SFTP の鍵をつなぐ(`connect`)・共有に置く(`upload`)・起こす/止める(`up`/`down`)・過去の分のジョブ(`job`)・障害の指示(`inject`)・ログ(`logs`)・消す(`delete`)。使い方はスクリプトの冒頭 |

## 画面の公開

- 画面は https://app.example.com 。誰でも届き、門はアプリのログイン(利用者とパスワードは `seed` が作り、VM の `.secrets/demo-users.json` にある)。
- 名前は公開 IP `example-vmPublicIP` の DNS ラベル `racopilot`。NSG `capstone-nsg` は `allow-https`(443、Internet から)と `allow-ssh-home`(22、自宅の IP から)だけを開ける。
- HTTPS を終えるのは compose の `caddy`(profile `public`、`deploy/docker/Caddyfile`)。証明書は Let's Encrypt から TLS-ALPN-01 で取るので 80 番は開けない。証明書は volume `caddy` に残す。
- 送り元のアドレスは caddy → console(nginx、ネットワーク `edge` からだけ信用)→ api(`FORWARDED_ALLOW_IPS`)と引き継ぐ。監査記録と認証の失敗の間引きはこれで送り元ごとに効く。

## 取り込みの進み具合の画面(Grafana)

- URL は https://app.example.com/grafana/ 。caddy が `/grafana*` を `grafana:3000` に渡す。門は Grafana 自身のログインで、
  利用者は `admin`、パスワードは VM の `~/capstone-v2/.secrets/grafana.password`(`deploy/secrets.sh` が作る)。
  読むには `deploy/azure/run.sh <<<'cat /home/vmuser/capstone-v2/.secrets/grafana.password'`。
- Grafana は admin のパスワードを最初に起動したときだけ自分の DB(volume `grafana`)に入れる。そのあとファイルを変えても、
  画面のパスワードは変わらない。画面でパスワードを変えたときは、ファイルも同じ値に書き換えておく。
- 部品は compose の profile `observe`(kafka-exporter、cadvisor、prometheus、grafana)。`vm-deploy.sh` がほかの部品と一緒に起こす。
  ダッシュボード(uid `intake`)は `deploy/observe/dashboard.py` で `deploy/observe/grafana/dashboards/intake.json` を作り直す(JSON は手で直さない)。
  部品ごとの速さは、部品が自分で数えた件数から出す。Flink の4つは Prometheus reporter(ポート 9249)の演算子ごとの件数で、
  FLINK_PROPERTIES に reporter を持つ compose で作った checks-* / intake-* からだけ取れる。collector と loader は
  `racopilot.metrics`(ポート 9464)で、数える版のイメージで作り直したものからだけ取れる。

### 計測中に観測用の部品だけを載せ替える

Prometheus の設定と Grafana のダッシュボードは、イメージに焼いてある(`deploy/compose.yaml`。ClickHouse と caddy の設定も同じ)。`vm-deploy.sh` は載せるたびに
コードのフォルダを置き換えるので、bind で渡すと、作り直されなかったコンテナが古いフォルダを読み続けるため。

計測中の部品を止めずに、観測用の部品だけを新しいコミットにするには、名前を渡して載せる。

```bash
deploy/azure/deploy.sh <コミット> prometheus grafana   # 数え方を変えたときは kafka-exporter や cadvisor も
```

- compose は、依存先(kafka-exporter、kafka)を、定義が変わったときだけ作り直す。載せる前に、VM の
  `~/capstone-v2/deploy/compose.yaml` と、載せるコミットの compose.yaml で、依存先の定義が同じことを確かめる。
- 数え方の口を足した部品(collector、loader、Flink)は、その部品を作り直すまで数字を出さない。

## 画面の確かめ用の環境

計測に使う VM(`example-vm`)で画面を触ると、API の呼び出しや是正・承認が計測の数字と DB を汚す。画面に組み込んだ合成データ
(`console/src/api/fixtures.ts`)では、サーバーの本当の動き(権限、上限、Copilot、エラー、DB の形)を通らない。そこで、本番と
同じ作りから流し続ける部分を抜いた小さな環境を別に置き、決まった種で作った固定のデータを入れる(2026-12-15、本人の判断)。

- 画面: https://ui.example.com 。門はアプリのログイン。利用者は計測の VM と同じく `seed` が作り、
  パスワードはこの VM の `~/capstone-v2/.secrets/demo-users.json` にある(読むには `AZ_VM=example-ui-vm deploy/azure/run.sh`)。
  固定のデータに戻しても、パスワードは変わらない。
- 動かす部品: api、console、caddy、PostgreSQL、ClickHouse(と keeper)、保管庫(vault、vault-postgres)、qdrant、executor、
  OCS の代役。取り込み(Kafka、Flink の intake・checks、collector、loader)、送り手、degree-refresh は動かさない。
  選ぶのは VM の `~/capstone.env` の `SERVICES`(`vm-deploy.sh` が読む。compose は計測の VM と同じファイルのまま)。
- 古い記録を消す決まり(`ANALYTICS_RETENTION`)は off。固定のデータの日付(2026-11-30〜12-13)は過ぎていくので、on だと消える。
- 置き場所: 別の地域(`exampleregion`)。the region は、このサブスクリプションでは小さな大きさが作れない
  (2026-12-15、全部 `NotAvailableForSubscription`。B シリーズの割り当ては残っているが在庫が無い)。
  本番の VNet とは別の VNet(`example-ui-vnet`)に置き、本番の VM の Kafka・OCS の口には届かない。NSG(`example-ui-nsg`)は 443 だけ。
- この VM では、コンテナから外への接続の大きいパケットが届かない(2026-12-16、ビルドの中の `uv sync` が pypi.org との TLS の
  握手で止まった。VM 自身の接続は通り、コンテナのネットワークの MTU を 1400 にすると通る)。`ui-env.sh` の `create` と `deploy` が、
  転送する TCP の MSS を 1360 に抑える決まりを systemd(`clamp-mss.service`)に置き、起動のたびに掛ける。
- 合成データのデモ用なので、ログインの画面に、利用者を選ぶだけで入れるボタンがある(API の `DEMO_LOGIN=on`。`ui-env.sh` が
  `~/capstone.env` に書く)。計測の VM では off のまま。
- Copilot は計測の VM と同じ OpenAI の鍵を使う(Key Vault の `openai-api-key` の読み取りを、この VM の ID にもその秘密だけ与えた)。
- 確認用の置き場(`fe-preview.sh`)は、この環境の API を呼ぶ。push 前の画面はそこで、push 済みの画面はこの環境の画面で確かめる。

| 資源(`example-rg`) | 大きさ | 月の費用(定価、2026-12-15) |
|---|---|---|
| VM `example-ui-vm` | Standard_D2as_v6(2 vCPU・8 GB) | 約 $93.4($0.128/時) |
| OS ディスク | Standard SSD E6(64 GB) | 約 $5.5 |
| 公開 IP `example-ui-ip`(DNS ラベル `example-ui`) | Standard 静的 | 約 $3.7 |
| VNet・NSG・NIC | | 0 |
| 固定のデータとコード(`examplestorage` のコンテナ `ui-fixture`) | 数百 MB | $0.1 未満 |
| 合計 | | **約 $103/月**。`ui-env.sh stop` で止めると、VM の分($93)は掛からない |

### 使い方

```bash
deploy/azure/ui-env.sh create              # 一度だけ(済み)。VM と周りを作り、Docker と ~/capstone.env を置く
deploy/azure/ui-env.sh deploy [コミット]    # push 済みのコミットを載せる(既定 HEAD)。データは変えない
deploy/azure/ui-env.sh reset               # 固定のデータに戻す(数分)。触って変わった状態(是正、承認、確定、メモ、Copilot の会話、監査)は消える
deploy/azure/ui-env.sh stop | start        # 使わない間は止める
```

- VM は GitHub の deploy key を持たない。`deploy` は、そのコミットの `git archive` を `ui-fixture/code/` に置き、その URL を
  `deploy.sh`(`CODE_URL`)に渡す。VM は自分の ID(マネージド ID)で取り、中に書かれたコミットが合うか確かめてから載せる。
- `examplestorage` は共有キー(SAS)を断る設定なので、置き場の読み書きは Entra の権限で行う。コンテナ `ui-fixture` にだけ、
  サービスプリンシパル `example-vm-deployer` に Storage Blob Data Contributor、VM の ID に Storage Blob Data Reader を付けた(`create`)。
- `reset` は、部品を止め、DB の volume(PostgreSQL、保管庫の PostgreSQL、ClickHouse、keeper、qdrant)を固定のデータに
  入れ替え、OCS の代役を初期状態(`ocs_seed.json`)から起こし直し、いま載っているコミットで `deploy` をもう一度流す
  (DB の形もそこで当たる)。最後に `seed` で利用者を入れ直す。

### 固定のデータ

- 作り方: このセッションのコンテナ(`dev/up.sh` の Docker)で、計測の VM と同じ構成の一式を起こし、
  `opsim.generate --seed 7` のデータ(加入者 7,043 人、2026-11-30〜12-13、山で毎秒 50 件。利用記録 約 2,900 万件)を
  取り込みの一式に一度だけ通した(`docs/live-operator.md` の「手元で動かす」の 1〜5)。流し終えて止めたあとの DB の volume を、
  `ui-env.sh snapshot <名前>` で `ui-fixture/fixture/<名前>.tar`(約 1.6 GB)に置いた。`ui-fixture/fixture/CURRENT` が、
  `reset` が使うものを指す。中の `MANIFEST.md` に、作ったコミットと開いているインシデントの一覧がある。
- 中には、このデータを読むのに要る鍵(PostgreSQL のパスワード 2 つと、保管庫の鍵)と、OCS の代役の初期状態も入る。
  鍵はこのデータのためだけに作ったもので、計測の VM の鍵とは違う。データと同じ所にしか意味が無いので、一緒に置く。
- 手元の一式で作ったのは、Azure の小さな VM では取り込み(Flink、Kafka)を流せず、計測の VM では計測を汚すため。
  作るときだけ変えたこと(どれも結果の中身は変えない): Kafka の量の上限を外した(下の 1)、ClickHouse の式の機械語への
  変換を切り、構文解析の上限を上げた(下の 2)、検査の TaskManager を手元の大きさ(5 GB)にした。
- 作り直すのは、データの作りや検知が変わって、画面で見るものが古くなったとき。

いまの固定のデータ `seed7-6d8cc86`(仮。下の「仮である理由」)で開いているインシデント(13 件):

| 課題文の場面 | インシデント | アラーム |
|---|---|---|
| 料金の誤り | Rating mismatch · rating group roam-data · tariff TRF-023(加入者 416) | 478 |
| 仲介の欠落 | File sequence gap · element …(装置ごとに 6 件。1 件は MEDIATION_IN_OUT_DIFF・FILE_COUNT_MISMATCH を含む) | 73〜197 |
| 二重課金 | Duplicate charge +1 · element …(2 件) | 390、551 |
| 相手先 | Unrated usage · partner AREX1(加入者 5,970)、Settlement mismatch +1 · element … | 4,954、353 |
| 不正 | 0 円の不正(INVALID_ZERO_RATING 77)は、File sequence gap +1 · element NE_ZTDVBFZ4DVMJ にまとめられた。Balance discontinuity · CIRCLE00(原因の1位 fraud) | 77、1,007 |
| (雑音) | Unparseable lines · no common scope(PARSE_REJECT。下の 3) | 14,066 |

仮である理由(作っていて見つけたこと。2026-12-15):

1. 検査が出す `ra.finding`・`ra.alarm` は状態が変わるたびに出直すので、14 日分で 2,400 万通ほどになる。loader(一番遅い段)が
   遅れると、量の上限(1 区画 64 MB)で読む前に消え、loader は先頭から読み直す(検知の結果が欠ける)。
2. アラームの数が多いと、まとめ(bundling)の問い合わせ(アラームごとの条件を OR でつないだもの)が、ClickHouse の既定の
   設定では、式の機械語への変換で 30 分以上止まり、それを切ると構文解析の上限(`max_parser_backtracks`)で断られる。
3. 送り手の SMS の連続送信(8aa8eaa)が、閉じたファイルの作成時刻より後の時刻の記録を作る。取り込みはそれを約 74 万件
   `EVENT_TIME_IN_FUTURE` で退け、PARSE_REJECT のアラームが 14,066 件できる(2 の原因)。
3 を直したら、作り直して `snapshot` で置き直す。

## 入り方

- 入るのはサービスプリンシパル `example-vm-deployer`(アプリの ID `00000000-0000-0000-0000-000000000000`、
  サブスクリプションの所有者)。
- その ID とクライアントシークレットは、クラウドの環境(`capstone-v2`)のネットワークの秘密として、
  `login.microsoftonline.com` に Basic 認証で保存してある。通信の段階でヘッダーとして付くので、
  セッションの中には秘密が無い。`arm.sh` はアプリの ID もシークレットも送らずにトークンを取る
  (Microsoft のトークンの窓口は `client_secret_basic` を受け付ける)。
- `az login --service-principal` は使えない。`az` はシークレットを本文で送り、ヘッダーより本文が優先されるため。
- 別の環境から使うときは、その環境にも同じネットワークの秘密を入れる。

## シークレットの期限

`cloud-env` は 2027-12-14 に切れる。切れたら、サブスクリプションの管理者が新しいシークレットを作り
(Azure のポータルの「アプリの登録 → example-vm-deployer → 証明書とシークレット」)、
クラウドの環境の設定のネットワークの秘密(`login.microsoftonline.com`、ユーザー名 = アプリの ID、パスワード = シークレット)を入れ直す。

## 作り方(サブスクリプションの管理者が az login して一度だけ流した)

```bash
SUB=$(az account show --query id -o tsv)
APP=$(az ad app create --display-name example-vm-deployer --query appId -o tsv)
az ad sp create --id "$APP"
az role assignment create --assignee "$APP" --role Contributor --scope "/subscriptions/$SUB/resourceGroups/example-rg"
az ad app credential reset --id "$APP" --append --display-name cloud-env --years 1   # 出た値をネットワークの秘密に入れる
```

## 外部のサービスの鍵(Key Vault)

外部のサービスの鍵は Key Vault `example-kv`(`example-rg`、the region、権限は Azure の RBAC)に置く。
ディスクにも、リポジトリにも、VM の上のファイルにも置かない。

| 秘密の名前 | 中身 | 読む物 |
|---|---|---|
| `openai-api-key` | OpenAI の API キー | VM の上の `api`。起動時に、VM のマネージド ID で読む(`KEY_VAULT_URL`、`vm-deploy.sh` が渡す) |

- 読めるのは VM のマネージド ID だけ(Key Vault Secrets User)。書けるのはサブスクリプションの管理者(Key Vault Secrets Officer)。
- 値を入れる・入れ替えるのは管理者が Azure のポータルで行う(Key Vault → シークレット → 生成/インポート、または新しいバージョン)。
  入れ替えた後は `deploy.sh HEAD api` で `api` を作り直すと読み直す。
- サービスプリンシパル `example-vm-deployer` は 2026-12-14 からサブスクリプションの所有者(本人の判断)。
  Key Vault のサービスの登録と、上の権限の割り当てに使った。

## PostgreSQL の形(Flyway)への移し方(1回だけ)

2026-12-15 に、PostgreSQL の形の当て方を、`schema.sql` を毎回流すやり方から Flyway の版(`store/postgres/README.md`)に変えた。
VM の既存の DB(業務のストア `ra` と保管庫 `vault`)は、データを消さずに Flyway に移す。

- Flyway は、表があって履歴の表(`flyway_schema_history`)が無い DB には `migrate` を断る。断ると DB を使う部品が起きないので、
  **Flyway の版を含むコミットを初めて載せる前に**、いまの形がどの版に当たるかを履歴の表に書く(baseline)。
- 常に流す `migrate` には `baselineOnMigrate` を付けない(履歴の無い DB を黙って「当たっている」と見なすと、形の違う DB でも気づかない)。
- 2026-12-15 に VM の DB(載っていたのは 1ae616b)を pg_dump で取り、ra V1・vault V1 を当てた空の DB と比べて、同じ形だと確かめた。
  そのあと 1e6d536 以降を前のやり方で載せていれば、ra は V2 の形になっている。下の手順は、それを列の有無で見分ける。

手順(手元のセッションから。どれもデータを消さない):

```bash
# 1. baseline。VM の上で、いまの(古い)リポジトリのまま流す。新しい compose はまだ無いので、Flyway の公式のイメージを直接使う
deploy/azure/run.sh <<'SH'
set -euo pipefail
cd /home/vmuser/capstone-v2
C="docker compose -f deploy/compose.yaml"
P=$($C config --format json | python3 -c 'import json,sys; print(json.load(sys.stdin)["name"])')
fw() {   # ネットワーク ホスト DB(=利用者) 秘密のファイル フライウェイの引数…
  docker run --rm --network "${P}_$1" -v "$PWD/.secrets/$4:/pw:ro" --entrypoint sh flyway/flyway:13.13.0-alpine \
    -c 'FLYWAY_PASSWORD=$(cat /pw) exec flyway "$@"' flyway "-url=jdbc:postgresql://$2:5432/$3" "-user=$3" "${@:5}"
}
HAS_V2=$($C exec -T postgres psql -U ra -d ra -Atc \
  "select count(*) from information_schema.columns where table_name='subscriber_profile' and column_name='holder_since'")
RA=$([ "$HAS_V2" = 1 ] && echo 2 || echo 1)
echo "ra は V$RA の形、vault は V1 の形"
fw masked postgres ra pg.password baseline -baselineVersion=$RA "-baselineDescription=schema.sql まで"
fw clear vault-postgres vault vault-pg.password baseline -baselineVersion=1 "-baselineDescription=vault.sql まで"
SH

# 2. Flyway の版を含むコミットを載せる。migrate が baseline より後の版(ra V2 など)を当ててから、部品が起きる
deploy/azure/deploy.sh <コミット>

# 3. 確かめる
deploy/azure/run.sh <<'SH'
cd /home/vmuser/capstone-v2 && C="docker compose -f deploy/compose.yaml"
$C run --rm migrate info | grep -E '^\|'; $C run --rm vault-migrate info | grep -E '^\|'
SH
```

- 2 では、postgres と vault-postgres のコンテナが1回作り直される(initdb のファイルを付けなくなったため)。データ(volume)はそのまま。
  作り直しの数秒は DB に届かない。
- 手順 1 を2回流しても、Flyway が「もう baseline してある」と断るだけで、何も変わらない(2026-12-15 に手元で、1ae616b の作業ツリーで作った DB に 1〜3 を流して確かめた)。
- baseline の版を間違えると(実際より大きい版にすると)、その間の版が当たらないまま「当たった」と記録される。手順 1 の出力の版を確かめる。
  間違えたときは、履歴の表 `flyway_schema_history` を消して(表だけ。データの表には触れない)1 からやり直す。
