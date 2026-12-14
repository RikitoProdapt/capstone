#!/usr/bin/env bash
# 本番相当の量の測定で、記録を送る側の VM を作る・消す(docs/scale-test.md)。
#
#   deploy/azure/scale/load-vm.sh create     # 作る(10分ほど)
#   deploy/azure/scale/load-vm.sh delete     # 消す(VM、ディスク、NIC、つなぎ、VNet、NSG。費用を出し続けない)
#   deploy/azure/scale/load-vm.sh status
#
# - 受ける側の VM(example-vm)の CPU を奪わないよう、送る側は別の VM にする。
# - 契約(無料試用)の割り当ては地域ごとに 4 コアで、central India は受ける側が使い切っている。だから送る側は
#   別の地域(既定 exampleregion)に置き、受ける側の VNet と VNet ピアリングでつなぐ。外からは入れない(公開 IP なし、
#   NSG は既定の決まりだけ)。外へは出られる(パッケージを入れるため。defaultOutboundAccess)。
# - SSH は使わない(公開 IP が無く、入る口が無い)。管理者のパスワードは VM を作るのに要るだけなので、その場で
#   作って捨てる。台本は run.sh で流す(AZ_VM=capstone-load)。
set -euo pipefail
HERE=$(cd "$(dirname "$0")/.." && pwd)
ARM="$HERE/arm.sh"
RG=/resourceGroups/${AZ_RG:-example-rg}
LOC=${LOAD_LOCATION:-exampleregion}
SIZE=${LOAD_VM_SIZE:-Standard_D4as_v5}
NAME=capstone-load
NET=Microsoft.Network
MAIN_VNET="$RG/providers/$NET/virtualNetworks/example-vmVNET"
VNET="$RG/providers/$NET/virtualNetworks/$NAME-vnet"
NSG="$RG/providers/$NET/networkSecurityGroups/$NAME-nsg"
NIC="$RG/providers/$NET/networkInterfaces/$NAME-nic"
VM="$RG/providers/Microsoft.Compute/virtualMachines/$NAME"
NETV="api-version=2024-05-01"
SUB=${AZURE_SUBSCRIPTION_ID:-00000000-0000-0000-0000-000000000000}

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

case "${1:-}" in
create)
  "$ARM" PUT "$NSG?$NETV" "{\"location\":\"$LOC\",\"properties\":{\"securityRules\":[]}}" >/dev/null
  wait_ok "$NSG" "$NETV"
  "$ARM" PUT "$VNET?$NETV" "{\"location\":\"$LOC\",\"properties\":{\"addressSpace\":{\"addressPrefixes\":[\"10.1.0.0/16\"]},\"subnets\":[{\"name\":\"load\",\"properties\":{\"addressPrefix\":\"10.1.0.0/24\",\"defaultOutboundAccess\":true,\"networkSecurityGroup\":{\"id\":\"/subscriptions/$SUB$NSG\"}}}]}}" >/dev/null
  wait_ok "$VNET" "$NETV"
  for pair in "$MAIN_VNET|$VNET|to-load" "$VNET|$MAIN_VNET|to-main"; do
    IFS='|' read -r from to pname <<< "$pair"
    "$ARM" PUT "$from/virtualNetworkPeerings/$pname?$NETV" \
      "{\"properties\":{\"remoteVirtualNetwork\":{\"id\":\"/subscriptions/$SUB$to\"},\"allowVirtualNetworkAccess\":true,\"allowForwardedTraffic\":false}}" >/dev/null
  done
  wait_ok "$MAIN_VNET/virtualNetworkPeerings/to-load" "$NETV"
  wait_ok "$VNET/virtualNetworkPeerings/to-main" "$NETV"
  "$ARM" PUT "$NIC?$NETV" "{\"location\":\"$LOC\",\"properties\":{\"ipConfigurations\":[{\"name\":\"ip\",\"properties\":{\"subnet\":{\"id\":\"/subscriptions/$SUB$VNET/subnets/load\"},\"privateIPAllocationMethod\":\"Dynamic\"}}]}}" >/dev/null
  wait_ok "$NIC" "$NETV"
  "$ARM" PUT "$VM?api-version=2024-07-01" "$(python3 - "$LOC" "$SIZE" "/subscriptions/$SUB$NIC" <<'PY'
import json, secrets, sys
loc, size, nic = sys.argv[1:4]
password = secrets.token_urlsafe(32) + "aA1!"  # その場で作って捨てる。SSH も使わない(入る口が無い)
print(json.dumps({
  "location": loc,
  "properties": {
    "hardwareProfile": {"vmSize": size},
    "storageProfile": {
      "imageReference": {"publisher": "Canonical", "offer": "ubuntu-24_04-lts", "sku": "server", "version": "latest"},
      "osDisk": {"createOption": "FromImage", "deleteOption": "Delete", "diskSizeGB": 64,
                 "managedDisk": {"storageAccountType": "StandardSSD_LRS"}}},
    "osProfile": {"computerName": "capstone-load", "adminUsername": "vmuser", "adminPassword": password,
                  "linuxConfiguration": {"disablePasswordAuthentication": False}},
    "networkProfile": {"networkInterfaces": [{"id": nic, "properties": {"deleteOption": "Delete"}}]},
  },
}))
PY
)" >/dev/null
  wait_ok "$VM" "api-version=2024-07-01"
  "$ARM" GET "$NIC?$NETV" | python3 -c 'import json,sys; print("送る側の VM:", json.load(sys.stdin)["properties"]["ipConfigurations"][0]["properties"]["privateIPAddress"])'
  ;;
delete)
  "$ARM" DELETE "$VM?api-version=2024-07-01" >/dev/null 2>&1 || true
  gone "$VM" "api-version=2024-07-01"
  "$ARM" DELETE "$NIC?$NETV" >/dev/null 2>&1 || true   # deleteOption で VM と一緒に消えるはずだが、念のため
  gone "$NIC" "$NETV"
  "$ARM" DELETE "$MAIN_VNET/virtualNetworkPeerings/to-load?$NETV" >/dev/null 2>&1 || true
  "$ARM" DELETE "$VNET/virtualNetworkPeerings/to-main?$NETV" >/dev/null 2>&1 || true
  gone "$MAIN_VNET/virtualNetworkPeerings/to-load" "$NETV"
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
    if "capstone-load" in r["name"]: print(r["type"], r["name"], r["location"])'
  ;;
*)
  echo "使い方: $0 create | delete | status" >&2
  exit 2
  ;;
esac
