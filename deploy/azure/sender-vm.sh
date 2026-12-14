#!/usr/bin/env bash
# 送り手(通信会社の代わり、opsim.live)を、受ける側(example-vm)とは別の VM で動かす。
#
#   deploy/azure/sender-vm.sh create      # 送り手の VM を作る(10分ほど)
#   deploy/azure/sender-vm.sh connect     # 受ける側の SFTP と鍵を整え、いまの送り手の状態ごと、送り手を移して起こす
#   deploy/azure/sender-vm.sh start | stop | logs
#   deploy/azure/sender-vm.sh rate <毎秒の件数 | default>   # 山の量を変えて起こし直す(受ける側を測るとき。docs/live-operator.md)
#   deploy/azure/sender-vm.sh inject <opsim.inject の引数…>   # 障害を起こす・止める・一覧・報告(送り手の VM の上で)
#   deploy/azure/sender-vm.sh delete      # 消す(VM、ディスク、NIC、つなぎ、VNet、NSG。費用を出し続けない)
#   deploy/azure/sender-vm.sh status
#
# 届け方は本物と同じ(docs/contracts.md 4章):
# - 利用記録と精算のファイルは、受ける側の SFTP の受け口(compose の sftp、VM のプライベート IP の 2222)に置く。
#   collector が拾う。
# - チャージとログは、受ける側の Kafka の VNET の口(プライベート IP の 29092)に流す。
# - 料金の版は、受ける側の OCS の代役(プライベート IP の 8090)を読む。
# どれも VNet の中だけ。送り手の VM は公開 IP を持たず、外からは入れない。
#
# - 契約(無料試用)の割り当ては地域ごとに 4 コアで、central India は受ける側が使い切っている。だから送り手は別の地域
#   (既定 exampleregion)に置き、受ける側の VNet と VNet ピアリングでつなぐ。
# - 入り方は run.sh(Managed Run Command。AZ_VM=capstone-sender)。管理者のパスワードは VM を作るのに要るだけなので、
#   その場で作って捨てる。SFTP の鍵は送り手の VM の上で作り、公開鍵だけを受ける側に置く。
# - connect のあと、受ける側の vm-deploy.sh は送り手を起こさず SFTP の受け口を起こす(data/runtime/sftp/authorized_keys
#   があるとき)。受ける側に戻すには、送り手を stop し、その状態を受ける側の data/runtime/live に戻して鍵を消す。
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
ARM="$HERE/arm.sh"
RG=/resourceGroups/${AZ_RG:-example-rg}
LOC=${SENDER_LOCATION:-exampleregion}
SIZE=${SENDER_VM_SIZE:-Standard_D4as_v5}
NAME=capstone-sender
NET=Microsoft.Network
MAIN_VNET="$RG/providers/$NET/virtualNetworks/example-vmVNET"
VNET="$RG/providers/$NET/virtualNetworks/$NAME-vnet"
NSG="$RG/providers/$NET/networkSecurityGroups/$NAME-nsg"
NIC="$RG/providers/$NET/networkInterfaces/$NAME-nic"
VM="$RG/providers/Microsoft.Compute/virtualMachines/$NAME"
NETV="api-version=2024-05-01"
SUB=${AZURE_SUBSCRIPTION_ID:-00000000-0000-0000-0000-000000000000}
WORKERS=${SENDER_WORKERS:-}   # 送り手のプロセスの数(既定は装置の台数 replicas。manifest)

on_sender() { AZ_VM=$NAME AS_USER=${1:-} "$HERE/run.sh"; }
on_receiver() { AS_USER=${1:-} "$HERE/run.sh"; }

wait_ok() {   # 作り終わるまで待つ
  for _ in $(seq 1 90); do
    st=$("$ARM" GET "$1?$2" | python3 -c 'import json,sys; print(json.load(sys.stdin)["properties"].get("provisioningState"))')
    [ "$st" = Succeeded ] && return 0
    [ "$st" = Failed ] && { echo "$1: Failed" >&2; return 1; }
    sleep 10
  done
  echo "$1: 時間切れ" >&2
  return 1
}

gone() {      # 消し終わるまで待つ
  for _ in $(seq 1 90); do
    "$ARM" GET "$1?$2" >/dev/null 2>&1 || return 0
    sleep 10
  done
  return 1
}

receiver_ip() {
  "$ARM" GET "$RG/providers/$NET/networkInterfaces/example-vmVMNic?$NETV" |
    python3 -c 'import json,sys; print(json.load(sys.stdin)["properties"]["ipConfigurations"][0]["properties"]["privateIPAddress"])'
}

case "${1:-}" in
create)
  "$ARM" PUT "$NSG?$NETV" "{\"location\":\"$LOC\",\"properties\":{\"securityRules\":[]}}" >/dev/null
  wait_ok "$NSG" "$NETV"
  "$ARM" PUT "$VNET?$NETV" "{\"location\":\"$LOC\",\"properties\":{\"addressSpace\":{\"addressPrefixes\":[\"10.1.0.0/16\"]},\"subnets\":[{\"name\":\"sender\",\"properties\":{\"addressPrefix\":\"10.1.0.0/24\",\"defaultOutboundAccess\":true,\"networkSecurityGroup\":{\"id\":\"/subscriptions/$SUB$NSG\"}}}]}}" >/dev/null
  wait_ok "$VNET" "$NETV"
  for pair in "$MAIN_VNET|$VNET|to-sender" "$VNET|$MAIN_VNET|to-main"; do
    IFS='|' read -r from to pname <<< "$pair"
    "$ARM" PUT "$from/virtualNetworkPeerings/$pname?$NETV" \
      "{\"properties\":{\"remoteVirtualNetwork\":{\"id\":\"/subscriptions/$SUB$to\"},\"allowVirtualNetworkAccess\":true,\"allowForwardedTraffic\":false}}" >/dev/null
  done
  wait_ok "$MAIN_VNET/virtualNetworkPeerings/to-sender" "$NETV"
  wait_ok "$VNET/virtualNetworkPeerings/to-main" "$NETV"
  "$ARM" PUT "$NIC?$NETV" "{\"location\":\"$LOC\",\"properties\":{\"ipConfigurations\":[{\"name\":\"ip\",\"properties\":{\"subnet\":{\"id\":\"/subscriptions/$SUB$VNET/subnets/sender\"},\"privateIPAllocationMethod\":\"Dynamic\"}}]}}" >/dev/null
  wait_ok "$NIC" "$NETV"
  "$ARM" PUT "$VM?api-version=2024-07-01" "$(python3 - "$LOC" "$SIZE" "/subscriptions/$SUB$NIC" <<'PY'
import json, secrets, sys
loc, size, nic = sys.argv[1:4]
password = secrets.token_urlsafe(32) + "aA1!"  # その場で作って捨てる(入る口は run.sh だけ)
print(json.dumps({
  "location": loc,
  "properties": {
    "hardwareProfile": {"vmSize": size},
    "storageProfile": {
      "imageReference": {"publisher": "Canonical", "offer": "ubuntu-24_04-lts", "sku": "server", "version": "latest"},
      "osDisk": {"createOption": "FromImage", "deleteOption": "Delete", "diskSizeGB": 64,
                 "managedDisk": {"storageAccountType": "StandardSSD_LRS"}}},
    "osProfile": {"computerName": "capstone-sender", "adminUsername": "vmuser", "adminPassword": password,
                  "linuxConfiguration": {"disablePasswordAuthentication": False}},
    "networkProfile": {"networkInterfaces": [{"id": nic, "properties": {"deleteOption": "Delete"}}]},
  },
}))
PY
)" >/dev/null
  wait_ok "$VM" "api-version=2024-07-01"
  # 道具: uv(Python の環境)。SFTP の鍵もここで作る(秘密鍵は VM から出ない)
  on_sender vmuser <<'SH'
set -e
cd ~
command -v uv >/dev/null || curl -LsSf https://astral.sh/uv/install.sh | sh >/dev/null
[ -f ~/.ssh/sender ] || { mkdir -p ~/.ssh && ssh-keygen -q -t ed25519 -N '' -C capstone-sender -f ~/.ssh/sender; }
echo "送り手の VM: $(hostname -I | awk '{print $1}')"
SH
  ;;
connect)
  RIP=$(receiver_ip)
  PUB=$(on_sender vmuser <<'SH' | sed -n 's/^PUB //p'
echo "PUB $(cat ~/.ssh/sender.pub)"
SH
)
  [ -n "$PUB" ] || { echo "送り手の公開鍵が取れない(create を先に)" >&2; exit 1; }
  # 受ける側: 鍵と SFTP の受け口を整え、ここで動いている送り手を止めて(開いたファイルを置き、状態を書いてから止まる)、
  # その状態と世界(コード、データセットの終わり、公開データの集計)を、送り手が取る荷物にする
  { printf 'PUB=%q\n' "$PUB"; cat <<'SH'; } | on_receiver vmuser
set -euo pipefail
cd ~/capstone-v2
C="docker compose -f deploy/compose.yaml"
S=data/runtime/sftp
mkdir -p $S/bundle data/runtime/inbox
[ -f $S/ssh_host_ed25519_key ] || ssh-keygen -q -t ed25519 -N '' -f $S/ssh_host_ed25519_key
echo "$PUB" > $S/authorized_keys
$C --profile live stop live >/dev/null 2>&1 || true
rm -f $S/bundle/*
git --git-dir=$HOME/capstone-v2.git archive "$(cat DEPLOYED_COMMIT)" simulator > $S/bundle/code.tar
tar -cf $S/bundle/data.tar data/generated/manifest.json data/generated/live_state.json data/generated/live_state.bin \
  data/generated/ocs_seed.json data/generated/ocs_subscribers.csv data/raw/telco-churn data/derived
tar -cf $S/bundle/state.tar -C data/runtime/live .
$C --profile sender up -d sftp kafka ocs >/dev/null 2>&1
$C ps --format '{{.Service}}\t{{.Status}}' | grep -E '^(sftp|kafka|ocs|collector)'
SH
  # 送り手: 荷物を取って広げ、送り手を systemd のサービスにして起こす
  { printf 'RIP=%q WORKERS=%q\n' "$RIP" "$WORKERS"; cat <<'SH'; } | on_sender vmuser
set -euo pipefail
cd ~
mkdir -p ~/.ssh && ssh-keyscan -t ed25519 -p 2222 "$RIP" 2>/dev/null > ~/.ssh/known_hosts
rm -rf ~/sender.new && mkdir -p ~/sender.new/state && cd ~/sender.new
sftp -q -i ~/.ssh/sender -P 2222 -b - "opsim@$RIP" >/dev/null <<EOF
get bundle/code.tar
get bundle/data.tar
get bundle/state.tar
EOF
tar -xf code.tar && tar -xf data.tar && tar -xf state.tar -C state && rm -f *.tar
cd simulator && ~/.local/bin/uv sync -q --no-dev && cd ..
cd ~ && rm -rf sender.old && { [ -d sender ] && mv sender sender.old || true; } && mv sender.new sender
W=${WORKERS:-$(python3 -c 'import json; print(json.load(open("sender/data/generated/manifest.json")).get("replicas", 1))')}
cat > ~/sender/run.sh <<EOF
#!/usr/bin/env bash
cd ~/sender/simulator
# 山の量: 既定は過去14日と同じ(manifest)。~/sender-peak-rate があればその値(sender-vm.sh rate)
PR=\$(cat ~/sender-peak-rate 2>/dev/null || true)
exec .venv/bin/python -m opsim.live --bootstrap $RIP:29092 --ocs http://$RIP:8090 \\
  --data ../data/generated --raw ../data/raw --derived ../data/derived --state ../state \\
  --inbox sftp://opsim@$RIP:2222/inbox --inbox-key ~/.ssh/sender --workers $W --report-every 60 \\
  \${PR:+--peak-rate \$PR}
EOF
chmod +x ~/sender/run.sh
sudo tee /etc/systemd/system/opsim-live.service >/dev/null <<EOF
[Unit]
Description=operator stand-in (opsim.live)
After=network-online.target
[Service]
User=vmuser
ExecStart=/home/vmuser/sender/run.sh
Restart=always
RestartSec=10
TimeoutStopSec=90
KillSignal=SIGTERM
StandardOutput=append:/home/vmuser/sender/live.log
StandardError=append:/home/vmuser/sender/live.log
[Install]
WantedBy=multi-user.target
EOF
sudo systemctl daemon-reload && sudo systemctl enable --now opsim-live >/dev/null 2>&1
sleep 20
systemctl is-active opsim-live
tail -3 ~/sender/live.log
SH
  ;;
start|stop)
  echo "sudo systemctl $1 opsim-live && systemctl is-active opsim-live || true" | on_sender vmuser
  ;;
logs)
  echo "tail -20 ~/sender/live.log" | on_sender vmuser
  ;;
rate)
  [ -n "${2:-}" ] || { echo "使い方: $0 rate <毎秒の件数 | default>" >&2; exit 2; }
  { printf 'R=%q\n' "$2"; cat <<'SH'; } | on_sender vmuser
if [ "$R" = default ]; then rm -f ~/sender-peak-rate; else echo "$R" > ~/sender-peak-rate; fi
sudo systemctl restart opsim-live && sleep 90 && tail -2 ~/sender/live.log
SH
  ;;
inject)
  shift
  RIP=$(receiver_ip)
  { printf 'set --'; printf ' %q' "$@"; printf '\nRIP=%q\n' "$RIP"; cat <<'SH'; } | on_sender vmuser
cd ~/sender/simulator
KAFKA_BOOTSTRAP=$RIP:29092 OPSIM_LIVE_STATE=../state .venv/bin/python -m opsim.inject "$@"
SH
  ;;
delete)
  "$ARM" DELETE "$VM?api-version=2024-07-01" >/dev/null 2>&1 || true
  gone "$VM" "api-version=2024-07-01"
  "$ARM" DELETE "$NIC?$NETV" >/dev/null 2>&1 || true
  gone "$NIC" "$NETV"
  "$ARM" DELETE "$MAIN_VNET/virtualNetworkPeerings/to-sender?$NETV" >/dev/null 2>&1 || true
  "$ARM" DELETE "$VNET/virtualNetworkPeerings/to-main?$NETV" >/dev/null 2>&1 || true
  gone "$MAIN_VNET/virtualNetworkPeerings/to-sender" "$NETV"
  "$ARM" DELETE "$VNET?$NETV" >/dev/null 2>&1 || true
  gone "$VNET" "$NETV"
  "$ARM" DELETE "$NSG?$NETV" >/dev/null 2>&1 || true
  gone "$NSG" "$NETV"
  echo "消した: $NAME(VM、ディスク、NIC、つなぎ、VNet、NSG)"
  ;;
status)
  "$ARM" GET "$RG/resources" | python3 -c '
import json,sys
for r in json.load(sys.stdin)["value"]:
    if "capstone-sender" in r["name"]: print(r["type"], r["name"], r["location"])'
  ;;
*)
  echo "使い方: $0 create | connect | start | stop | logs | inject … | delete | status" >&2
  exit 2
  ;;
esac
