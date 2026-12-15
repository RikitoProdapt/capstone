# Azure の操作

どのセッションからでも、次のツールで操作できる。どれも Azure の管理 API を HTTPS で呼ぶだけで、鍵や SSH は要らない
(クラウドのセッションからは HTTPS 以外の外向きの通信が通らないので、SSH では VM に届かない)。

| ツール | すること |
|---|---|
| `deploy/azure/arm.sh <METHOD> <パス> [本文]` | Azure の管理 API(ARM)を呼ぶ。`arm.sh token` でトークンだけを出す |
| `deploy/azure/run.sh [スクリプト]` | VM(`example-rg` / `example-vm`)の上でシェルスクリプトを root で実行し、出力を返す(Managed Run Command。ほかのスレッドと同時に実行できる。`AS_USER=vmuser` でその利用者として実行) |
| `deploy/azure/deploy.sh [コミット] [コンポーネント …]` | push 済みのコミットを VM にデプロイして作り直す(VM の上でロックを取り、再デプロイは同時に1つずつ) |
| `deploy/azure/rebuild.sh <イメージのタグ>` | VM の中身(volume、data/runtime、data/generated、data/landing)を空にし、事業者側(Container Apps)で過去の14日を作り直して受ける側の入り口(SFTP と Kafka)に届け、その続きの送り手を起こす。量は `PEAK_RATE` `SUBSCRIBERS` `REPLICAS` などで決める。**データを消すので、本人の許可を得てから** |
| `deploy/azure/fe-preview.sh` | 作業中の画面(console)をビルドして、確認用の置き場(ストレージ `examplefrontend` の静的サイト、https://examplefrontend.z00.web.core.windows.net/ )に載せる。VM には触らない。画面は公開中の API を呼ぶ。確認用で、デモと提出は VM の画面を使う |
| `deploy/azure/sender-aca.sh <サブコマンド>` | 送り手(通信会社の代わり、`opsim-engine`)を Azure Container Apps(環境 `opsim-env`、受ける側の VNet の中)で動かす。作る(`create`)・イメージを作る(`build`。ACR Tasks は無料試用で使えないので Container Apps のジョブで作る)・SFTP の鍵をつなぐ(`connect`)・共有に置く(`upload`)・起こす/止める(`up`/`down`)・過去の分のジョブ(`job`)・障害の指示(`inject`)・ログ(`logs`)・消す(`delete`)。使い方はスクリプトの冒頭 |

## 画面の公開

- 画面は https://app.example.com 。誰でも届き、門はアプリのログイン(利用者とパスワードは `seed` が作り、VM の `.secrets/demo-users.json` にある)。
- 名前は公開 IP `example-vmPublicIP` の DNS ラベル `racopilot`。NSG `capstone-nsg` は `allow-https`(443、Internet から)と `allow-ssh-home`(22、自宅の IP から)だけを開ける。
- HTTPS を終えるのは compose の `caddy`(profile `public`、`deploy/docker/Caddyfile`)。証明書は Let's Encrypt から TLS-ALPN-01 で取るので 80 番は開けない。証明書は volume `caddy` に残す。
- 送り元のアドレスは caddy → console(nginx、ネットワーク `edge` からだけ信用)→ api(`FORWARDED_ALLOW_IPS`)と引き継ぐ。監査記録と認証の失敗の間引きはこれで送り元ごとに効く。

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
