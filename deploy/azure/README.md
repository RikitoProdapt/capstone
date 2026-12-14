# Azure の VM への指示

VM(`example-rg` / `example-vm`)には、`deploy.sh` から `az vm run-command` で指示を送る。SSH も本人の PC も使わない。

## ログイン

クラウドのセッションは毎回新しいコンテナで始まるので、人のログインは残らない。人の代わりに、
サービスプリンシパル `example-vm-deployer`(この VM を読むことと run-command を送ることだけを許した Azure のアカウント)で入る。
`deploy.sh` は、ログインしていなければ次の環境変数で入る。

| 変数 | 中身 | 置き場 |
|---|---|---|
| `AZURE_TENANT_ID` | テナントの ID | クラウドの環境の設定(秘密ではない) |
| `AZURE_CLIENT_ID` | `example-vm-deployer` のアプリの ID | クラウドの環境の設定(秘密ではない) |
| `AZURE_CLIENT_SECRET` | `example-vm-deployer` のクライアントシークレット | クラウドの環境の設定。本人が Azure のポータルで作って入れる。チャットには書かない |

az が無いコンテナでは `uv tool install --prerelease=allow --python 3.12 "azure-cli>=2.70"` で入れる。

## 一度だけの準備(サブスクリプションの管理者が az login して流す)

```bash
SUB=$(az account show --query id -o tsv)
RG=/subscriptions/$SUB/resourceGroups/example-rg
VM=$RG/providers/Microsoft.Compute/virtualMachines/example-vm
az role definition create --role-definition '{
  "Name": "example-vm-run-command",
  "Description": "example-vm に run-command を送るだけ",
  "Actions": ["Microsoft.Compute/virtualMachines/read",
              "Microsoft.Compute/virtualMachines/runCommand/action",
              "Microsoft.Compute/locations/operations/read"],
  "AssignableScopes": ["'"$RG"'"]}'
APP=$(az ad app create --display-name example-vm-deployer --query appId -o tsv)
az ad sp create --id "$APP"
az role assignment create --assignee "$APP" --role example-vm-run-command --scope "$VM"
```

クライアントシークレットは、Azure のポータルの「アプリの登録 → example-vm-deployer → 証明書とシークレット」で作り、
値をクラウドの環境の設定の `AZURE_CLIENT_SECRET` に入れる。期限が来たら作り直して入れ直す。
