# Azure の VM への指示

VM(`example-rg` / `example-vm`)には、`deploy.sh` から `az vm run-command` で指示を送る。SSH も本人の PC も使わない。

## ログイン

クラウドのセッションは毎回新しいコンテナで始まるので、人のログインは残らない。人の代わりに、
サービスプリンシパル `example-vm-deployer`(`example-rg` の共同作成者)で入る。
`deploy.sh` は、ログインしていなければ次の環境変数で入る。

| 変数 | 中身 | 置き場 |
|---|---|---|
| `AZURE_TENANT_ID` | テナントの ID | クラウドの環境の変数(秘密ではない) |
| `AZURE_SUBSCRIPTION_ID` | サブスクリプションの ID | クラウドの環境の変数(秘密ではない) |
| `AZURE_CLIENT_ID` | `example-vm-deployer` のアプリの ID | クラウドの環境の変数(秘密ではない) |
| `AZURE_CLIENT_SECRET` | `example-vm-deployer` のクライアントシークレット | クラウドの環境の変数。本人が Azure のポータルで作って入れる。チャットには書かない |

`az` は、クラウドの環境の準備の台本で `/usr/local/bin/az` に入る(`uv tool install --prerelease=allow --python 3.12 "azure-cli>=2.70"`)。

## 作り方(サブスクリプションの管理者が az login して一度だけ流した)

```bash
SUB=$(az account show --query id -o tsv)
APP=$(az ad app create --display-name example-vm-deployer --query appId -o tsv)
az ad sp create --id "$APP"
az role assignment create --assignee "$APP" --role Contributor --scope "/subscriptions/$SUB/resourceGroups/example-rg"
```

クライアントシークレットは、Azure のポータルの「アプリの登録 → example-vm-deployer → 証明書とシークレット」で作り、
値をクラウドの環境の変数 `AZURE_CLIENT_SECRET` に入れる。期限が来たら作り直して入れ直す。
