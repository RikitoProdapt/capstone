#!/usr/bin/env bash
# 画面の確かめ用の環境(UI 用の環境)。本番と同じ作りから、流し続ける部分(取り込み、検査、送り手)を抜いた小さな VM に、
# 決まった種(--seed 7)で作った固定のデータを入れる。触って状態が変わっても、reset の1手で固定のデータに戻せる。
# 計測に使う VM(example-vm)とそのデータには触らない。使い方と、固定のデータの中身は README.md の「画面の確かめ用の環境」。
#
#   deploy/azure/ui-env.sh create              # VM と、その周り(VNet、NSG、公開 IP)を作り、Docker を入れる(一度だけ)
#   deploy/azure/ui-env.sh deploy [コミット]    # push 済みのコミットを載せる(既定 HEAD。deploy.sh を宛先を変えて使う)
#   deploy/azure/ui-env.sh reset [固定データ]   # 固定のデータに戻す(既定 ui-fixture/fixture/CURRENT が指すもの)
#   deploy/azure/ui-env.sh snapshot <名前>      # 手元の一式(このコンテナの Docker)の DB を、固定のデータとして書き出して置く
#   deploy/azure/ui-env.sh start | stop         # VM を起こす / 止める(割り当てを外す。止めている間は VM の費用が掛からない)
#
# - VM は GitHub の deploy key を持たない。コードは、このコミットの git archive をストレージ(STORE のコンテナ ui-fixture)に置き、
#   VM が自分の ID(マネージド ID)で取る(deploy.sh の CODE_URL)。固定のデータも同じ置き場から取る。
#   STORE は共有キー(SAS)を断る設定なので、読み書きは Entra の権限で行う: このセッションのサービスプリンシパルはこのコンテナに
#   書ける(Storage Blob Data Contributor)、VM の ID は読むだけ(Storage Blob Data Reader)。どちらも create が付ける。
# - VM ごとの決まり(公開する名前、起こす部品、古い記録を消さない)は VM の ~/capstone.env にあり、vm-deploy.sh が読む。
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=$(cd "$HERE/../.." && pwd)
ARM="$HERE/arm.sh"
RG=example-rg
# the region は、小さな大きさがこのサブスクリプションでは作れない(2026-12-15、NotAvailableForSubscription)。
# 割り当て(0/10)と在庫のある別の地域に置く。固定のデータとコードの置き場(STORE)は the region のまま
LOC=exampleregion
VM_NAME=example-ui-vm
SIZE=${UI_VM_SIZE:-Standard_D2as_v6}   # 2 vCPU・8 GB
DNS=example-ui
HOST=$DNS.$LOC.cloudapp.azure.com
STORE=examplestorage
CONTAINER=ui-fixture
PREVIEW_ORIGIN=https://examplefrontend.z00.web.core.windows.net   # 確認用の置き場(fe-preview.sh)。この環境の API を呼ぶ
# 動かす部品。名前で起こすと、それが待つ部品(PostgreSQL、ClickHouse、保管庫の PostgreSQL)も起きる
SERVICES="api console vault qdrant executor ocs crm"   # ocs・crm は事業者側の代役(是正の実行と照合、苦情の更新の宛先)
# 固定のデータに入る volume(compose の名前 racopilot_ を付けて置く)。ocs・crm は入れない(戻すときに空にし、初期状態から起こす)
VOLUMES="pg vault_pg clickhouse keeper qdrant"
P="/resourceGroups/$RG/providers"
VM="$P/Microsoft.Compute/virtualMachines/$VM_NAME"

B="https://$STORE.blob.core.windows.net/$CONTAINER"
STOK=""
stok() { [ -n "$STOK" ] || STOK=$("$ARM" token https://storage.azure.com/.default); echo "$STOK"; }
blob() {   # <METHOD> <置き場の中の名前と問い合わせ> [curl の引数 …]
  local m=$1 path=$2; shift 2
  curl -sS --fail-with-body -X "$m" "$B/$path" -H "Authorization: Bearer $(stok)" -H 'x-ms-version: 2023-11-03' "$@"
}
put_big() {   # <ファイル> <置き場の名前>。64MB ずつ(1回の PUT の上限を超えるため)
  local f=$1 name=$2 tmp ids=() i=0 id
  tmp=$(mktemp -d)
  split -b 64M -d -a 4 "$f" "$tmp/part."
  for part in "$tmp"/part.*; do
    id=$(printf 'b%06d' "$i" | base64)
    blob PUT "$name?comp=block&blockid=$(python3 -c 'import sys,urllib.parse; print(urllib.parse.quote(sys.argv[1], safe=""))' "$id")" -T "$part" -o /dev/null
    ids+=("$id"); i=$((i + 1))
  done
  rm -rf "$tmp"
  { echo '<?xml version="1.0" encoding="utf-8"?><BlockList>'; printf '<Latest>%s</Latest>' "${ids[@]}"; echo '</BlockList>'; } |
    blob PUT "$name?comp=blocklist" --data-binary @- -o /dev/null
}
# VM の上で、VM の ID で置き場のファイルを取る(<URL> <出す先>)。run.sh に渡すスクリプトの頭に付ける
VM_GET='mi_get() { local t; t=$(curl -sSf -H Metadata:true "http://169.254.169.254/metadata/identity/oauth2/token?api-version=2018-02-01&resource=https://storage.azure.com/" | python3 -c "import json,sys; print(json.load(sys.stdin)[\"access_token\"])"); curl -sSf -H "Authorization: Bearer $t" -H "x-ms-version: 2023-11-03" -o "$2" "$1"; }'
on_vm() { AZ_VM=$VM_NAME "$HERE/run.sh" "$@"; }

# コンテナを通る TCP の MSS を抑える(VM の上で流すスクリプト)。この VM では、コンテナから外への接続のうち大きいパケットが
# 届かず、TLS の握手の途中で止まる(2026-12-16: pypi.org への uv sync がビルドの中だけで止まり、ネットワークの MTU を 1400 に
# すると通った。VM 自身の接続は通る)。経路の MTU を当てにせず、転送する TCP の SYN で MSS を 1360 にする。
# 起動のたびに掛かるよう systemd に置く(動いているコンテナが言語モデルを呼ぶ接続にも効く)。何度流しても同じ。
CLAMP_MSS=$(cat <<'SH'
cat > /etc/systemd/system/clamp-mss.service <<'UNIT'
[Unit]
Description=Clamp TCP MSS for forwarded (container) traffic
After=docker.service
Wants=docker.service
[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/bin/sh -c 'iptables -t mangle -C FORWARD -p tcp --tcp-flags SYN,RST SYN -j TCPMSS --set-mss 1360 2>/dev/null || iptables -t mangle -A FORWARD -p tcp --tcp-flags SYN,RST SYN -j TCPMSS --set-mss 1360'
[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable --now clamp-mss.service >/dev/null 2>&1
systemctl restart clamp-mss.service
iptables -t mangle -S FORWARD | grep -q 'set-mss 1360' && echo "MSS を 1360 に抑えた"
SH
)
clamp_mss() { printf '%s\n' "$CLAMP_MSS" | on_vm | grep -v '^\[std' || true; }

# VM の ~/capstone.env を、ここの決まりにそろえる(create の後に増えた決まりも。何度流しても同じ)。
# - SERVICES: 起こす部品。部品が増えたら、ここを直せば次の deploy から起きる
# - DEMO_LOGIN=on: 合成データのデモ用の環境なので、パスワードなしで好きな利用者に入る口を開く。計測の VM には書かないので、
#   そちらでは口が閉じたまま
sync_env() {
  on_vm <<SH | grep -v '^\[std' || true
f=/home/vmuser/capstone.env
sed -i '/^SERVICES=/d; /^DEMO_LOGIN=/d' "\$f"
printf 'SERVICES="%s"\nDEMO_LOGIN=on\n' "$SERVICES" >> "\$f"
SH
}

wait_ok() {   # <パス>: provisioningState が Succeeded になるまで待つ
  local s
  for _ in $(seq 120); do
    s=$("$ARM" GET "$1" | python3 -c 'import json,sys; print(json.load(sys.stdin)["properties"].get("provisioningState",""))')
    case "$s" in Succeeded) return 0 ;; Failed|Canceled) echo "$1: $s" >&2; return 1 ;; esac
    sleep 5
  done
  echo "$1: 終わらない" >&2; return 1
}

grant() {   # <範囲> <役割の ID> <主体の ID>。既にあれば何もしない(何度流してもよい)
  local sub name err
  sub=$("$ARM" GET "/resourceGroups/$RG" | python3 -c 'import json,sys; print(json.load(sys.stdin)["id"].split("/")[2])')
  name=$(python3 -c 'import uuid,sys; print(uuid.uuid5(uuid.NAMESPACE_URL, sys.argv[1]))' "$1|$2|$3")
  if ! err=$("$ARM" PUT "$1/providers/Microsoft.Authorization/roleAssignments/$name?api-version=2022-04-01" \
    "{\"properties\":{\"roleDefinitionId\":\"/subscriptions/$sub/providers/Microsoft.Authorization/roleDefinitions/$2\",\"principalId\":\"$3\",\"principalType\":\"ServicePrincipal\"}}" 2>&1 >/dev/null); then
    grep -q RoleAssignmentExists <<< "$err" || { echo "$err" >&2; return 1; }
  fi
}

create() {
  local nsg="$P/Microsoft.Network/networkSecurityGroups/example-ui-nsg" vnet="$P/Microsoft.Network/virtualNetworks/example-ui-vnet"
  local pip="$P/Microsoft.Network/publicIPAddresses/example-ui-ip" nic="$P/Microsoft.Network/networkInterfaces/example-ui-nic"
  local sub; sub=$("$ARM" GET "/resourceGroups/$RG" | python3 -c 'import json,sys; print(json.load(sys.stdin)["id"].split("/")[2])')
  local id="/subscriptions/$sub"
  local N="api-version=2024-05-01"
  # 開けるのは 443 だけ。SSH は開けない(操作は Managed Run Command)
  "$ARM" PUT "$nsg?$N" "{\"location\":\"$LOC\",\"properties\":{\"securityRules\":[{\"name\":\"allow-https\",\"properties\":{\"priority\":100,\"direction\":\"Inbound\",\"access\":\"Allow\",\"protocol\":\"Tcp\",\"sourceAddressPrefix\":\"Internet\",\"sourcePortRange\":\"*\",\"destinationAddressPrefix\":\"*\",\"destinationPortRange\":\"443\"}}]}}" >/dev/null
  wait_ok "$nsg?$N"
  # 本番の VNet(example-vmVNET)とは別にする。本番の VM の Kafka・OCS の口(VNet の中だけに開く)に届かないように
  "$ARM" PUT "$vnet?$N" "{\"location\":\"$LOC\",\"properties\":{\"addressSpace\":{\"addressPrefixes\":[\"10.31.0.0/24\"]},\"subnets\":[{\"name\":\"default\",\"properties\":{\"addressPrefix\":\"10.31.0.0/24\",\"networkSecurityGroup\":{\"id\":\"$id$nsg\"}}}]}}" >/dev/null
  wait_ok "$vnet?$N"
  "$ARM" PUT "$pip?$N" "{\"location\":\"$LOC\",\"sku\":{\"name\":\"Standard\"},\"properties\":{\"publicIPAllocationMethod\":\"Static\",\"dnsSettings\":{\"domainNameLabel\":\"$DNS\"}}}" >/dev/null
  wait_ok "$pip?$N"
  "$ARM" PUT "$nic?$N" "{\"location\":\"$LOC\",\"properties\":{\"ipConfigurations\":[{\"name\":\"ipconfig1\",\"properties\":{\"subnet\":{\"id\":\"$id$vnet/subnets/default\"},\"publicIPAddress\":{\"id\":\"$id$pip\"}}}]}}" >/dev/null
  wait_ok "$nic?$N"
  # 入るための鍵は捨てる(SSH は使わない。Azure は Linux の VM に鍵かパスワードを求める)
  local pub; pub=$(openssl genpkey -algorithm ed25519 | openssl pkey -pubout -outform DER | tail -c 32 |
    python3 -c 'import base64,struct,sys; k=sys.stdin.buffer.read(); s=lambda b: struct.pack(">I",len(b))+b
print("ssh-ed25519", base64.b64encode(s(b"ssh-ed25519")+s(k)).decode())')
  if ! "$ARM" GET "$VM?api-version=2024-07-01" >/dev/null 2>&1; then   # 作った後は作り直さない(鍵などは後から変えられない)
  "$ARM" PUT "$VM?api-version=2024-07-01" "$(cat <<JSON
{"location":"$LOC","identity":{"type":"SystemAssigned"},
 "properties":{"hardwareProfile":{"vmSize":"$SIZE"},
  "storageProfile":{"imageReference":{"publisher":"Canonical","offer":"ubuntu-24_04-lts","sku":"server","version":"latest"},
    "diskControllerType":"NVMe",
    "osDisk":{"createOption":"FromImage","diskSizeGB":64,"managedDisk":{"storageAccountType":"StandardSSD_LRS"},"deleteOption":"Delete"}},
  "osProfile":{"computerName":"$VM_NAME","adminUsername":"vmuser",
    "linuxConfiguration":{"disablePasswordAuthentication":true,"ssh":{"publicKeys":[{"path":"/home/vmuser/.ssh/authorized_keys","keyData":"$pub"}]}}},
  "networkProfile":{"networkInterfaces":[{"id":"$id$nic","properties":{"deleteOption":"Delete"}}]}}}
JSON
)" >/dev/null
  fi
  wait_ok "$VM?api-version=2024-07-01"
  # 権限。どれもその物1つだけに付ける
  local principal me cont="$P/Microsoft.Storage/storageAccounts/$STORE/blobServices/default/containers/$CONTAINER"
  principal=$("$ARM" GET "$VM?api-version=2024-07-01" | python3 -c 'import json,sys; print(json.load(sys.stdin)["identity"]["principalId"])')
  me=$("$ARM" token | python3 -c 'import base64,json,sys; p=sys.stdin.read().split(".")[1]; print(json.loads(base64.urlsafe_b64decode(p+"=="))["oid"])')
  "$ARM" PUT "$cont?api-version=2023-05-01" '{"properties":{"publicAccess":"None"}}' >/dev/null
  grant "$P/Microsoft.KeyVault/vaults/example-kv/secrets/openai-api-key" 4633458b-17de-408a-b874-0445c86b69e6 "$principal"  # Copilot の OpenAI の鍵(本番の VM と同じ読み方。README.md の Key Vault)
  grant "$cont" 2a2b9908-6ea1-4ae2-8e65-a410df84e7d1 "$principal"   # VM: 置き場を読む
  grant "$cont" ba92f5b4-2d11-453d-a403-e96b0029c9fe "$me"          # このセッションのサービスプリンシパル: 置き場に書く
  # Docker と、この VM の決まり(vm-deploy.sh が読む)
  on_vm <<SH
set -euo pipefail
if ! command -v docker >/dev/null; then curl -fsSL https://get.docker.com | sh >/tmp/docker-install.log 2>&1; fi
usermod -aG docker vmuser
cat > /home/vmuser/capstone.env <<'ENV'
# 画面の確かめ用の環境(deploy/azure/ui-env.sh が書いた)。vm-deploy.sh が読む
PUBLIC_HOST=$HOST
CONSOLE_ORIGINS=http://localhost:8080,$PREVIEW_ORIGIN
SERVICES="$SERVICES"
ANALYTICS_RETENTION=off
DEMO_LOGIN=on
ENV
chown vmuser: /home/vmuser/capstone.env
docker --version; docker compose version
SH
  clamp_mss
  echo "作った: $VM_NAME($SIZE)、https://$HOST"
}

deploy() {
  local sha; sha=$(git -C "$ROOT" rev-parse --verify "${1:-HEAD}^{commit}")
  git -C "$ROOT" fetch -q origin
  if ! git -C "$ROOT" branch -r --contains "$sha" | grep -q .; then echo "$sha は push されていない。push してから載せる。" >&2; exit 1; fi
  local f; f=$(mktemp)
  git -C "$ROOT" archive --format=tar.gz "$sha" > "$f"
  put_big "$f" "code/$sha.tar.gz"
  rm -f "$f"
  clamp_mss
  sync_env
  (cd "$ROOT" && AZ_VM=$VM_NAME CODE_URL="$B/code/$sha.tar.gz" "$HERE/deploy.sh" "$sha")
}

snapshot() {   # 手元の一式は止まっていること(書きかけの DB を固めない)
  local name=${1:?名前を渡す(例 seed7-20261215)}
  local C="docker compose -p racopilot -f $ROOT/deploy/compose.yaml"
  if [ -n "$($C ps -q 2>/dev/null)" ]; then echo "手元の一式が動いている。docker compose ... stop で止めてから書き出す。" >&2; exit 1; fi
  local out; out=$(mktemp -d)
  mkdir -p "$out/fx/volumes" "$out/fx/secrets" "$out/fx/generated"
  for v in $VOLUMES; do
    docker run --rm --entrypoint tar -v "racopilot_$v:/v:ro" -v "$out/fx/volumes:/out" postgres:17 -C /v -czf "/out/$v.tar.gz" .
  done
  # このデータを読むのに要る鍵(このデータのためだけに作った鍵。データと一緒にしか意味が無い)
  cp "$ROOT/.secrets/pg.password" "$ROOT/.secrets/vault-pg.password" "$ROOT/.secrets/vault.key" "$out/fx/secrets/"
  # OCS の代役の初期状態(料金の版と、それが指す加入者の残高の CSV)
  cp "$ROOT/data/generated/ocs_seed.json" "$ROOT/data/generated/$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["subscribers_file"])' "$ROOT/data/generated/ocs_seed.json")" "$out/fx/generated/"
  # 中身の一覧(作ったコミット、開いているインシデント)。書いておけば一緒に置く
  [ -f "$ROOT/data/fixture-manifest.md" ] && cp "$ROOT/data/fixture-manifest.md" "$out/fx/MANIFEST.md"
  tar -C "$out/fx" -cf "$out/fixture.tar" .
  put_big "$out/fixture.tar" "fixture/$name.tar"
  echo "$name" > "$out/CURRENT"; blob PUT fixture/CURRENT -H 'x-ms-blob-type: BlockBlob' -T "$out/CURRENT" -o /dev/null
  echo "置いた: $CONTAINER/fixture/$name.tar($(du -h "$out/fixture.tar" | cut -f1))。CURRENT を $name にした。"
  rm -rf "$out"
}

reset() {
  local name; name=${1:-$(blob GET fixture/CURRENT)}
  echo "戻す: $name"
  # 1. VM: 部品を止め、固定のデータの volume・鍵・OCS の初期状態に入れ替える(ロックは vm-deploy.sh と同じ)
  on_vm <<SH
set -euo pipefail
$VM_GET
exec 9> /home/vmuser/.deploy.lock
flock -w 1800 9
cd /home/vmuser/capstone-v2
C="docker compose -f deploy/compose.yaml"
T=\$(mktemp -d); trap 'rm -rf "\$T"' EXIT
mi_get "$B/fixture/$name.tar" "\$T/fixture.tar"
tar -C "\$T" -xf "\$T/fixture.tar"
\$C --profile public --profile jobs down --remove-orphans
for v in $VOLUMES ocs crm; do docker volume rm -f "racopilot_\$v" >/dev/null; done
for v in $VOLUMES; do
  docker volume create "racopilot_\$v" >/dev/null
  docker run --rm --entrypoint tar -v "racopilot_\$v:/v" -v "\$T/volumes:/in:ro" postgres:17 -C /v -xzf "/in/\$v.tar.gz"
done
install -o vmuser -g vmuser -m 444 "\$T"/secrets/* .secrets/
install -o vmuser -g vmuser -m 644 "\$T"/generated/* data/generated/
# 利用者のパスワードは、戻しても変えない(seed は demo-fixed-passwords.json の値を使う)
if [ -f .secrets/demo-users.json ]; then
  python3 -c 'import json,sys; u=json.load(open(sys.argv[1]))["users"]; json.dump({x["user_id"]: x["password"] for x in u}, open(sys.argv[2],"w"))' \
    .secrets/demo-users.json .secrets/demo-fixed-passwords.json
  chown vmuser: .secrets/demo-fixed-passwords.json; chmod 600 .secrets/demo-fixed-passwords.json
fi
echo "入れ替えた: $name"
SH
  # 2. いま載っているコミットで起こし直す(DB の形を当て、部品を起こす。deploy.sh と同じ道)
  local sha; sha=$(on_vm <<<'cat /home/vmuser/capstone-v2/DEPLOYED_COMMIT' | grep -Eo '^[0-9a-f]{40}$')
  deploy "$sha"
  # 3. 利用者(パスワードは前と同じ)
  on_vm <<'SH'
cd /home/vmuser/capstone-v2 && sudo -u vmuser docker compose -f deploy/compose.yaml --profile jobs run --rm seed 2>&1 | tail -2
SH
  echo "戻した: $name(https://$HOST)"
}

case "${1:-}" in
  create) create ;;
  deploy) shift; deploy "$@" ;;
  reset) shift; reset "$@" ;;
  snapshot) shift; snapshot "$@" ;;
  start) "$ARM" POST "$VM/start?api-version=2024-07-01" >/dev/null && echo "起こした(部品は restart: unless-stopped で起きる)" ;;
  stop) "$ARM" POST "$VM/deallocate?api-version=2024-07-01" >/dev/null && echo "止めた(割り当てを外した)" ;;
  *) sed -n '2,16p' "$0"; exit 2 ;;
esac
