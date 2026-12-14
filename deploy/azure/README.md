# Azure の操作

人のログインも `az` も SSH も使わない。どのセッションからでも、次の道具で操作できる。

| 道具 | すること |
|---|---|
| `deploy/azure/arm.sh <METHOD> <パス> [本文]` | Azure の管理の窓口(ARM)を呼ぶ。`arm.sh token` でトークンだけを出す |
| `deploy/azure/run.sh [台本]` | VM(`example-rg` / `example-vm`)の上で台本を root で流し、出力を返す(run-command) |
| `deploy/azure/deploy.sh [コミット] [部品 …]` | push 済みのコミットを VM に載せて作り直す |

## 入り方

- 入るのはサービスプリンシパル `example-vm-deployer`(アプリの ID `00000000-0000-0000-0000-000000000000`、
  `example-rg` の共同作成者)。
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
