#!/usr/bin/env bash
# 送り手(通信会社の代わり、イメージ opsim-simulator の opsim-engine)を Azure Container Apps で動かす。受ける側(example-vm)の VNet の中に置く。
#
#   deploy/azure/sender-aca.sh create                  # 置き場を作る(レジストリ、サブネット、環境、ファイル共有、鍵の金庫。20分ほど)
#   deploy/azure/sender-aca.sh build [git の参照]       # その版のイメージ opsim-simulator:<短い SHA> を作る(既定 HEAD。いまいるリポジトリ。
#                                                     # deploy/docker/simulator.Dockerfile)
#   deploy/azure/sender-aca.sh connect                 # SFTP の鍵を作り、受ける側に公開鍵を置いて受け口を起こす
#   deploy/azure/sender-aca.sh upload <手元> </data/… | /state/…>   # 共有にファイル(ディレクトリなら中身ごと)を置く
#   deploy/azure/sender-aca.sh pull <VM の上の道> </data/… | /state/…>   # 受ける側の VM のファイルを共有に置く
#   deploy/azure/sender-aca.sh snap                    # 状態(残高)の写しを /state/rebase に取り、その時刻 T を出す
#   deploy/azure/sender-aca.sh ls </data/… | /state/…>  # 共有の中を見る
#   deploy/azure/sender-aca.sh up <タグ> [追加の引数…]  # 送り手(アプリ opsim-sender、1台)を起こす・入れ替える
#   deploy/azure/sender-aca.sh down                    # 送り手を止める(止めている間は費用が出ない)
#   deploy/azure/sender-aca.sh operator <タグ>          # 通信会社の側の操作ページ(障害、流量)を起こす。外からは受ける側の
#                                                     # https://<VM>/carrier/(合言葉は金庫の opsim-operator-password)
#   deploy/azure/sender-aca.sh job <タグ> <コマンド…>   # 過去の分を作って流すジョブ opsim-history を1回走らせる
#                                                     # (例: python -m opsim.generate …。コマンドはそのまま)
#   deploy/azure/sender-aca.sh inject start GT5 | stop all | list | report   # 障害(opsim.inject。送り手の状態 /state に書く)
#   deploy/azure/sender-aca.sh job-wait [実行の名前]     # ジョブの実行が終わるまで待つ(失敗なら 1)
#   deploy/azure/sender-aca.sh job-status              # ジョブの実行の一覧
#   deploy/azure/sender-aca.sh logs [行数] | logs job [実行の名前] [行数]   # 標準出力の末尾(ログストリーム)
#   deploy/azure/sender-aca.sh status
#   deploy/azure/sender-aca.sh delete                  # 作った物を全部消す(費用を出し続けない)
#
# 順番は create → build → connect → upload(/data に world.json、live_state.json、live_state.bin。引き継ぐなら /state)→ up。
#
# 届け方は本物と同じ(docs/reference/contracts.md 4章)。どれも受ける側の VM のプライベート IP(VNet の中だけ)に届ける:
# - 利用記録と精算のファイルは、受ける側の SFTP の受け口(compose の sftp、2222)に置く。collector が拾う。
# - チャージとログは、受ける側の Kafka の VNET の口(29092)に流す。
# - 料金の版は、受ける側の OCS の代役(8090)を読む。
#
# 作る物(どれも example-rg、exampleregion。名前の末尾はサブスクリプションの ID の頭 8 文字):
# - サブネット opsim-aca(example-vmVNET の 10.0.2.0/24、Microsoft.App/environments に委ねる)。VM のサブネットには触らない。
# - Container Apps の環境 opsim-env(ワークロードプロファイルの環境、Consumption だけ、VNet の中だけ、入り口なし)。
#   ログの送り先は持たない(Log Analytics は費用が出る)。標準出力はログストリームで読む(logs)。
# - レジストリ opsim<末尾>(Basic、管理者のユーザーは無効)。アプリとジョブはユーザー割り当てのマネージド ID
#   opsim-sender-id(AcrPull)で引く。
# - ストレージ opsim<末尾>(Standard_LRS)の Azure Files の共有 opsim-state(/state)と opsim-data(/data。過去づくりの
#   ジョブが世界と過去の終わりを書き、送り手が読む)。環境に登録して、アプリとジョブに付ける。opsim-build はイメージを作るときの元と記録。
# - イメージは Container Apps のジョブ opsim-build(kaniko)が作って ACR に置く。手元に docker は無く、ACR Tasks は
#   無料試用のサブスクリプションでは使えない(TasksOperationsNotAllowed。2026-12-14 に確かめた)。ACR に書く鍵は、
#   このサービスプリンシパルのトークンを ACR の短い(3時間ほどの)トークンに替えたもので、作るたびにジョブの秘密に入れる。
# - 鍵の金庫 opsim-kv-<末尾>(Key Vault、権限は RBAC)。送り手の SFTP の秘密鍵(opsim-sftp-key)と、受け口の
#   ホスト鍵(opsim-known-hosts)を置く。送り手は通信会社の代わりで、受ける側とは別の当事者なので、受ける側の
#   金庫(example-kv)とは分ける。読めるのは opsim-sender-id(Key Vault Secrets User)、書けるのは
#   このサービスプリンシパル(Key Vault Secrets Officer)。アプリとジョブは Container Apps の秘密として参照し、
#   /secrets にファイルとして付ける(/secrets/sftp-key、/secrets/known_hosts)。
#
# - 秘密鍵は手元(このセッション)の python で作り、そのまま金庫に入れる。画面にもディスクにも出さない。
# - connect のあと、受ける側の vm-deploy.sh は送り手を起こさず SFTP の受け口を起こす(data/runtime/sftp/authorized_keys
#   があるとき)。2か所で送ると、同じ記録が2回届く。受ける側に戻すには、down して authorized_keys を消す。
# - 費用: アプリは動いている間だけ(Consumption。4 vCPU / 8Gi で 1 時間 0.44 ドルほど)。止めれば 0。
#   レジストリ(Basic)は 1 日 0.17 ドルほど、共有と金庫は使った分だけ(ごくわずか)。環境そのものは無料。
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
ARM="$HERE/arm.sh"
SUB=${AZURE_SUBSCRIPTION_ID:-00000000-0000-0000-0000-000000000000}
TENANT=${AZURE_TENANT_ID:-00000000-0000-0000-0000-000000000000}
RGNAME=${AZ_RG:-example-rg}
RG=/resourceGroups/$RGNAME
LOC=exampleregion
TAIL=${SUB:0:8}
ACR_NAME=opsim$TAIL
ST_NAME=opsim$TAIL
KV_NAME=opsim-kv-$TAIL
SUBNET_PREFIX=10.0.2.0/24
CPU=${SENDER_CPU:-4.0}          # アプリとジョブの1台の大きさ(Consumption は 1 vCPU につき 2Gi。加入者 5,000 万人の
                                # 残高は 800MB、裏で書くときの写しでもう 800MB。4Gi では何度も起き直した)
MEMORY=${SENDER_MEMORY:-8Gi}
JOB_PARALLELISM=${JOB_PARALLELISM:-1}
JOB_TIMEOUT=${JOB_TIMEOUT:-21600}   # ジョブの1台の時間の上限(秒)
BUILD_CPU=${BUILD_CPU:-4.0}         # イメージを作るジョブの大きさ(Consumption の上限)
BUILD_MEMORY=${BUILD_MEMORY:-8Gi}

APPV=api-version=2024-03-01
LOGV=api-version=2025-02-02-preview   # ジョブの実行のログストリーム(getAuthToken、replicas)は preview の版にしか無い
NETV=api-version=2024-05-01
ACRV=api-version=2023-07-01
STV=api-version=2023-05-01
KVV=api-version=2023-07-01
MIV=api-version=2023-01-31
AUTHV=api-version=2022-04-01

VNET="$RG/providers/Microsoft.Network/virtualNetworks/example-vmVNET"
SUBNET="$VNET/subnets/opsim-aca"
MI="$RG/providers/Microsoft.ManagedIdentity/userAssignedIdentities/opsim-sender-id"
ACR="$RG/providers/Microsoft.ContainerRegistry/registries/$ACR_NAME"
ST="$RG/providers/Microsoft.Storage/storageAccounts/$ST_NAME"
KV="$RG/providers/Microsoft.KeyVault/vaults/$KV_NAME"
ENV="$RG/providers/Microsoft.App/managedEnvironments/opsim-env"
APP="$RG/providers/Microsoft.App/containerApps/opsim-sender"
JOB="$RG/providers/Microsoft.App/jobs/${JOB_NAME:-opsim-history}"
BUILDJOB="$RG/providers/Microsoft.App/jobs/opsim-build"
KV_URL="https://$KV_NAME.vault.azure.net"

# 応答の JSON から1つの値を出す(点でつないだ道。無ければ空。応答が JSON でなければ空: 見に行く間の一時的な失敗で止まらない)
field() { python3 -c '
import json, sys
try:
    d = json.load(sys.stdin)
except ValueError:
    d = None
for k in sys.argv[1].split("."):
    d = d.get(k) if isinstance(d, dict) else None
print("" if d is None else d)' "$1"; }

exists() { "$ARM" GET "$1?$2" >/dev/null 2>&1; }

wait_ok() {   # 作り終わるまで待つ(既定 15 分)
  for _ in $(seq 1 "${3:-90}"); do
    st=$("$ARM" GET "$1?$2" | field properties.provisioningState || true)
    case "$st" in Succeeded) return 0 ;; Failed|Canceled) echo "$1: $st" >&2; return 1 ;; esac
    sleep 10
  done
  echo "$1: 時間切れ" >&2
  return 1
}

gone() {      # 消し終わるまで待つ
  for _ in $(seq 1 "${3:-90}"); do
    exists "$1" "$2" || return 0
    sleep 10
  done
  echo "$1: 消えない" >&2
  return 1
}

# 役割を割り当てる。名前は(範囲、役割、相手)から決めるので、流し直しても増えない
grant() {     # <範囲> <役割の ID> <相手の objectId>
  local name
  name=$(python3 -c 'import sys, uuid; print(uuid.uuid5(uuid.NAMESPACE_URL, "|".join(sys.argv[1:])))' "$1" "$2" "$3")
  "$ARM" PUT "$1/providers/Microsoft.Authorization/roleAssignments/$name?$AUTHV" \
    "{\"properties\":{\"roleDefinitionId\":\"/subscriptions/$SUB/providers/Microsoft.Authorization/roleDefinitions/$2\",\"principalId\":\"$3\",\"principalType\":\"ServicePrincipal\"}}" >/dev/null
}

receiver_ip() {
  "$ARM" GET "$RG/providers/Microsoft.Network/networkInterfaces/example-vmVMNic?$NETV" |
    python3 -c 'import json,sys; print(json.load(sys.stdin)["properties"]["ipConfigurations"][0]["properties"]["privateIPAddress"])'
}

on_receiver() { AS_USER=vmuser "$HERE/run.sh"; }

# アプリとジョブに共通の部分(レジストリ、秘密、付ける物、コンテナ)を JSON で出す。<タグ> <コンテナのコマンド…>
workload() {
  IMAGE="$ACR_NAME.azurecr.io/opsim-simulator:$1" MI_ID="/subscriptions/$SUB$MI" KV_URL="$KV_URL" CPU="$CPU" MEMORY="$MEMORY" \
    python3 - "${@:2}" <<'PY'
import json, os, sys
e = os.environ
mi = e["MI_ID"]
print(json.dumps({
    "registries": [{"server": e["IMAGE"].split("/")[0], "identity": mi}],
    "secrets": [
        {"name": "sftp-key", "keyVaultUrl": e["KV_URL"] + "/secrets/opsim-sftp-key", "identity": mi},
        {"name": "known-hosts", "keyVaultUrl": e["KV_URL"] + "/secrets/opsim-known-hosts", "identity": mi},
    ],
    "volumes": [
        {"name": "state", "storageType": "AzureFile", "storageName": "opsim-state"},
        {"name": "data", "storageType": "AzureFile", "storageName": "opsim-data-rw"},
        {"name": "secrets", "storageType": "Secret", "secrets": [
            {"secretRef": "sftp-key", "path": "sftp-key"}, {"secretRef": "known-hosts", "path": "known_hosts"}]},
    ],
    "container": {
        "name": "engine", "image": e["IMAGE"], "command": sys.argv[1:2], "args": sys.argv[2:],
        "resources": {"cpu": float(e["CPU"]), "memory": e["MEMORY"]},
        "volumeMounts": [{"volumeName": "state", "mountPath": "/state"}, {"volumeName": "data", "mountPath": "/data"},
                         {"volumeName": "secrets", "mountPath": "/secrets"}],
    },
}))
PY
}

# ログストリームから末尾を読む(ログの送り先を持たないので、読めるのは動いている・動いたばかりのレプリカだけ)
#   logstream <getAuthToken のパス> <レプリカの一覧の親(リビジョンかジョブの実行)> <行数>
logstream() {
  local token
  token=$("$ARM" POST "$1?$LOGV" | field properties.token)
  "$ARM" GET "$2/replicas?$LOGV" | python3 -c '
import json, sys
for r in json.load(sys.stdin)["value"]:
    for c in r["properties"].get("containers") or []:
        print(r["name"], c["name"], c.get("runningState"), c["logStreamEndpoint"])' | while read -r replica container state url; do
    echo "== $replica / $container($state)"
    # follow=false では過去の行が来ないので、follow=true で少しだけ読んで切る
    curl -s --max-time "${LOG_WAIT:-15}" -H "Authorization: Bearer $token" "$url?follow=true&tailLines=$3&output=text" || true
    echo
  done
}

# Azure Files の共有に置く・読む。鍵は、その場で ARM から作る 2 時間だけのアカウントの SAS
#   files put <共有> <手元のファイルかディレクトリ> <共有の中の道> | files get <共有> <道>(標準出力へ) | files ls <共有> [道]
#   | files copy <共有> <元の道> <先の道>
files() {
  local sas
  sas=$("$ARM" POST "$ST/listAccountSas?$STV" "{\"signedServices\":\"f\",\"signedResourceTypes\":\"sco\",\"signedPermission\":\"rwdlc\",\"signedProtocol\":\"https\",\"signedExpiry\":\"$(date -u -d '+2 hours' +%Y-%m-%dT%H:%MZ)\"}" | field accountSasToken)
  BASE="https://$ST_NAME.file.core.windows.net/$2" SAS=$sas python3 - "$1" "${@:3}" <<'PY'
import os, sys, requests
base, sas = os.environ["BASE"], os.environ["SAS"]
op, args = sys.argv[1], sys.argv[2:]
CHUNK = 4 << 20   # Files の1回の書き込みの上限
def url(path, q=""): return f"{base}/{requests.utils.quote(path.strip('/'))}?{q}{'&' if q else ''}{sas}"
def mkdirs(path):
    parts = [p for p in path.split("/") if p]
    for i in range(1, len(parts) + 1):
        r = requests.put(url("/".join(parts[:i]), "restype=directory"), timeout=60)
        if r.status_code not in (201, 409): r.raise_for_status()
def put(local, remote):
    size = os.path.getsize(local)
    mkdirs(os.path.dirname(remote))
    requests.put(url(remote), headers={"x-ms-type": "file", "x-ms-content-length": str(size)}, timeout=60).raise_for_status()
    with open(local, "rb") as f:
        for off in range(0, size, CHUNK):
            b = f.read(CHUNK)
            requests.put(url(remote, "comp=range"), data=b, timeout=300, headers={
                "x-ms-write": "update", "x-ms-range": f"bytes={off}-{off + len(b) - 1}"}).raise_for_status()
    print(f"置いた: {remote}({size} バイト)")
if op == "put":
    src, dest = args[0], args[1].strip("/")
    if os.path.isdir(src):
        for root, _, names in os.walk(src):
            for n in sorted(names):
                p = os.path.join(root, n)
                put(p, "/".join(x for x in (dest, os.path.relpath(p, src)) if x))
    else:
        put(src, dest)
elif op == "copy":   # 共有の中で写す(サーバーの側で写す。手元には落とさない)
    import time
    src, dest = args[0].strip("/"), args[1].strip("/")
    mkdirs(os.path.dirname(dest))
    requests.put(url(dest), headers={"x-ms-copy-source": url(src), "x-ms-version": "2021-06-08"}, timeout=60).raise_for_status()
    while True:
        h = requests.head(url(dest), headers={"x-ms-version": "2021-06-08"}, timeout=60).headers
        if h.get("x-ms-copy-status") != "pending":
            break
        time.sleep(2)
    assert h.get("x-ms-copy-status") == "success", h.get("x-ms-copy-status-description")
    print(f"写した: {src} → {dest}({h.get('Content-Length')} バイト)")
elif op == "ls":
    import xml.etree.ElementTree as ET
    r = requests.get(url(args[0] if args else "", "restype=directory&comp=list&include=Timestamps"), headers={"x-ms-version": "2021-06-08"}, timeout=60)
    r.raise_for_status()
    for e in ET.fromstring(r.content).iter():
        if e.tag in ("File", "Directory"):
            size = e.findtext("Properties/Content-Length") or "-"
            print(f"{e.tag[0]} {size:>12} {e.findtext('Properties/LastModified') or '':32} {e.findtext('Name')}")
else:
    r = requests.get(url(args[0]), timeout=300)
    r.raise_for_status()
    sys.stdout.buffer.write(r.content)
PY
}

case "${1:-}" in
create)
  "$ARM" PUT "$SUBNET?$NETV" "{\"properties\":{\"addressPrefix\":\"$SUBNET_PREFIX\",\"delegations\":[{\"name\":\"aca\",\"properties\":{\"serviceName\":\"Microsoft.App/environments\"}}]}}" >/dev/null
  "$ARM" PUT "$MI?$MIV" "{\"location\":\"$LOC\"}" >/dev/null
  "$ARM" PUT "$ACR?$ACRV" "{\"location\":\"$LOC\",\"sku\":{\"name\":\"Basic\"},\"properties\":{\"adminUserEnabled\":false}}" >/dev/null
  "$ARM" PUT "$ST?$STV" "{\"location\":\"$LOC\",\"kind\":\"StorageV2\",\"sku\":{\"name\":\"Standard_LRS\"},\"properties\":{\"minimumTlsVersion\":\"TLS1_2\",\"allowBlobPublicAccess\":false,\"supportsHttpsTrafficOnly\":true}}" >/dev/null
  "$ARM" PUT "$KV?$KVV" "{\"location\":\"$LOC\",\"properties\":{\"tenantId\":\"$TENANT\",\"sku\":{\"family\":\"A\",\"name\":\"standard\"},\"enableRbacAuthorization\":true,\"softDeleteRetentionInDays\":7}}" >/dev/null
  wait_ok "$SUBNET" "$NETV"
  wait_ok "$ACR" "$ACRV"
  wait_ok "$ST" "$STV"
  wait_ok "$KV" "$KVV"
  for share in opsim-state opsim-data opsim-build; do
    "$ARM" PUT "$ST/fileServices/default/shares/$share?$STV" '{"properties":{"shareQuota":100}}' >/dev/null
  done
  MI_PID=$("$ARM" GET "$MI?$MIV" | field properties.principalId)
  ME=$("$ARM" token | python3 -c 'import base64,json,sys; t=sys.stdin.read().split(".")[1]; print(json.loads(base64.urlsafe_b64decode(t+"="*(-len(t)%4)))["oid"])')
  grant "$ACR" 7f951dda-4ed3-4680-a7ca-43fe172d538d "$MI_PID"   # AcrPull
  grant "$KV" 4633458b-17de-408a-b874-0445c86b69e6 "$MI_PID"    # Key Vault Secrets User
  grant "$KV" b86a8fe4-44ce-4948-aee5-eccb2c155cd7 "$ME"        # Key Vault Secrets Officer(connect が書く)
  # 環境(VNet の中だけ、入り口なし、ログの送り先なし)。基盤のリソースグループ opsim-env-infra は環境と一緒に消える
  "$ARM" PUT "$ENV?$APPV" "{\"location\":\"$LOC\",\"properties\":{\"vnetConfiguration\":{\"infrastructureSubnetId\":\"/subscriptions/$SUB$SUBNET\",\"internal\":true},\"workloadProfiles\":[{\"name\":\"Consumption\",\"workloadProfileType\":\"Consumption\"}],\"infrastructureResourceGroup\":\"opsim-env-infra\"}}" >/dev/null
  wait_ok "$ENV" "$APPV" 180
  KEY=$("$ARM" POST "$ST/listKeys?$STV" | python3 -c 'import json,sys; print(json.load(sys.stdin)["keys"][0]["value"])')
  # 環境に登録する名前 → 共有。opsim-data は、過去づくりのジョブが書くので読み書き(登録の後から変えられないので名前を別にした)
  for pair in opsim-state:opsim-state opsim-data-rw:opsim-data opsim-build:opsim-build; do
    "$ARM" PUT "$ENV/storages/${pair%%:*}?$APPV" "$(printf '{"properties":{"azureFile":{"accountName":"%s","accountKey":"%s","shareName":"%s","accessMode":"ReadWrite"}}}' \
      "$ST_NAME" "$KEY" "${pair##*:}")" >/dev/null
  done
  echo "作った: 環境 opsim-env、レジストリ $ACR_NAME.azurecr.io、共有 $ST_NAME/{opsim-state,opsim-data,opsim-build}、金庫 $KV_NAME"
  ;;
build)
  # いまいるリポジトリの git の版を tar.gz にして共有 opsim-build に置き、ジョブ opsim-build(kaniko)で作って ACR に置く。
  # 作った記録は共有の logs/<SHA>.log に残る(ジョブが終わるとログストリームでは読めないため)
  REF=${2:-HEAD}
  SHA=$(git rev-parse --short=12 "$REF^{commit}")
  REG=$ACR_NAME.azurecr.io
  TMP=$(mktemp -d)
  trap 'rm -rf "$TMP"' EXIT
  git archive --format=tar.gz -o "$TMP/src.tar.gz" "$SHA"
  files put opsim-build "$TMP/src.tar.gz" "src/$SHA.tar.gz" >/dev/null
  RT=$(curl -sS --fail -X POST "https://$REG/oauth2/exchange" -d grant_type=access_token -d "service=$REG" -d "tenant=$TENANT" \
    --data-urlencode "access_token=$("$ARM" token)" | field refresh_token)
  BODY=$(RT=$RT python3 - "$LOC" "/subscriptions/$SUB$ENV" "$REG" "$SHA" "$BUILD_CPU" "$BUILD_MEMORY" <<'PY'
import base64, json, os, sys
loc, env, reg, sha, cpu, mem = sys.argv[1:7]
auth = base64.b64encode(("00000000-0000-0000-0000-000000000000:" + os.environ["RT"]).encode()).decode()
log = f"/workspace/logs/{sha}.log"
run = (f"mkdir -p /workspace/logs && /kaniko/executor --context tar:///workspace/src/{sha}.tar.gz"
       f" --dockerfile deploy/docker/simulator.Dockerfile --destination {reg}/opsim-simulator:{sha}"
       f" --cache=true --cache-repo {reg}/opsim-simulator-cache --custom-platform linux/amd64 --log-format text > {log} 2>&1;"
       f" rc=$?; echo \"exit $rc\" >> {log}; rm -f /workspace/src/{sha}.tar.gz; exit $rc")
print(json.dumps({
    "location": loc,
    "properties": {
        "environmentId": env, "workloadProfileName": "Consumption",
        "configuration": {"triggerType": "Manual", "replicaTimeout": 7200, "replicaRetryLimit": 0,
                          "manualTriggerConfig": {"parallelism": 1, "replicaCompletionCount": 1},
                          # ACR に書く鍵(docker の config.json)。作るたびに入れ替える
                          "secrets": [{"name": "docker-config", "value": json.dumps({"auths": {reg: {"auth": auth}}})}]},
        "template": {
            "containers": [{"name": "kaniko", "image": "gcr.io/kaniko-project/executor:v1.23.2-debug",
                            "command": ["/busybox/sh", "-c", run], "env": [{"name": "DOCKER_CONFIG", "value": "/creds"}],
                            "resources": {"cpu": float(cpu), "memory": mem},
                            "volumeMounts": [{"volumeName": "build", "mountPath": "/workspace"},
                                             {"volumeName": "creds", "mountPath": "/creds"}]}],
            "volumes": [{"name": "build", "storageType": "AzureFile", "storageName": "opsim-build"},
                        {"name": "creds", "storageType": "Secret",
                         "secrets": [{"secretRef": "docker-config", "path": "config.json"}]}],
        },
    },
}))
PY
)
  "$ARM" PUT "$BUILDJOB?$APPV" "$BODY" >/dev/null
  wait_ok "$BUILDJOB" "$APPV"
  EXEC=$("$ARM" POST "$BUILDJOB/start?$APPV" | field name)
  echo "作り始めた: opsim-simulator:$SHA($EXEC)"
  while :; do
    STATE=$("$ARM" GET "$BUILDJOB/executions/$EXEC?$APPV" | field properties.status || true)
    case "$STATE" in Succeeded|Failed|Stopped|Degraded) break ;; esac
    sleep 20
  done
  files get opsim-build "logs/$SHA.log" | tail -n "${BUILD_LOG_LINES:-30}" || true
  echo "終わり: $STATE(opsim-simulator:$SHA)"
  [ "$STATE" = Succeeded ]
  ;;
connect)
  exists "$KV" "$KVV" || { echo "create を先に" >&2; exit 1; }
  RIP=$(receiver_ip)
  # 送り手の鍵: 手元で作り、秘密鍵はそのまま金庫へ(出さない)。出すのは公開鍵だけ。役割の割り当てが届くまで待つ
  PUB=$(KV_URL=$KV_URL KV_TOKEN=$("$ARM" token https://vault.azure.net/.default) python3 - <<'PY'
import os, time, requests
from cryptography.hazmat.primitives import serialization as s
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
k = Ed25519PrivateKey.generate()
private = k.private_bytes(s.Encoding.PEM, s.PrivateFormat.OpenSSH, s.NoEncryption()).decode()
public = k.public_key().public_bytes(s.Encoding.OpenSSH, s.PublicFormat.OpenSSH).decode() + " opsim-aca"
for _ in range(30):
    r = requests.put(os.environ["KV_URL"] + "/secrets/opsim-sftp-key?api-version=7.4", json={"value": private},
                     headers={"Authorization": "Bearer " + os.environ["KV_TOKEN"]}, timeout=30)
    if r.status_code != 403: break
    time.sleep(10)
r.raise_for_status()
print(public)
PY
)
  # 受ける側: ホスト鍵(無ければ作る)と送り手の公開鍵を置き、SFTP の受け口を起こす。ホスト鍵の公開鍵を返す
  HOSTKEY=$({ printf 'PUB=%q\n' "$PUB"; cat <<'SH'; } | on_receiver | sed -n 's/^HOST //p'
set -euo pipefail
cd ~/capstone-v2
S=data/runtime/sftp
mkdir -p $S data/runtime/inbox
[ -f $S/ssh_host_ed25519_key ] || ssh-keygen -q -t ed25519 -N '' -f $S/ssh_host_ed25519_key
echo "$PUB" > $S/authorized_keys
docker compose -f deploy/compose.yaml --profile sender up -d sftp >/dev/null 2>&1
echo "HOST $(cut -d' ' -f1,2 $S/ssh_host_ed25519_key.pub)"
SH
)
  [ -n "$HOSTKEY" ] || { echo "受ける側のホスト鍵が取れない" >&2; exit 1; }
  KNOWN="[$RIP]:2222 $HOSTKEY" KV_URL=$KV_URL KV_TOKEN=$("$ARM" token https://vault.azure.net/.default) python3 - <<'PY'
import os, requests
requests.put(os.environ["KV_URL"] + "/secrets/opsim-known-hosts?api-version=7.4", json={"value": os.environ["KNOWN"] + "\n"},
             headers={"Authorization": "Bearer " + os.environ["KV_TOKEN"]}, timeout=30).raise_for_status()
PY
  echo "つないだ: 送り手の公開鍵 $PUB"
  echo "          受け口 [$RIP]:2222 $HOSTKEY"
  # 動いている送り手は、起こし直すと新しい鍵を読む
  A=$("$ARM" GET "$APP?$APPV" 2>/dev/null || true)
  if [ -n "$A" ] && [ "$(field properties.runningStatus <<< "$A")" = Running ]; then
    REV=$(field properties.latestRevisionName <<< "$A")
    "$ARM" POST "$APP/revisions/$REV/restart?$APPV" >/dev/null && echo "起こし直した: $REV"
  fi
  ;;
pull)   # 受ける側の VM の上のファイルを、送り手の共有に置く(VM が共有に直接書く。2 時間だけの SAS を渡す)
  [ $# -eq 3 ] || { echo "使い方: $0 pull <VM の上の道> </data/… | /state/…>" >&2; exit 2; }
  case "$3" in /data/*) SHARE=opsim-data ;; /state/*) SHARE=opsim-state ;; *) echo "置き場は /data か /state" >&2; exit 2 ;; esac
  sas=$("$ARM" POST "$ST/listAccountSas?$STV" "{\"signedServices\":\"f\",\"signedResourceTypes\":\"sco\",\"signedPermission\":\"rwc\",\"signedProtocol\":\"https\",\"signedExpiry\":\"$(date -u -d '+2 hours' +%Y-%m-%dT%H:%MZ)\"}" | field accountSasToken)
  DEST=${3#/${SHARE#opsim-}/}
  { printf 'SRC=%q BASE=%q SAS=%q DEST=%q\n' "$2" "https://$ST_NAME.file.core.windows.net/$SHARE" "$sas" "$DEST"
    cat <<'SH'
SRC="$SRC" BASE="$BASE" SAS="$SAS" DEST="$DEST" python3 - <<'PY'
import os, urllib.parse, urllib.request
src, base, sas, dest = (os.environ[k] for k in ("SRC", "BASE", "SAS", "DEST"))
def url(p, q=""): return f"{base}/{urllib.parse.quote(p)}?{q}{'&' if q else ''}{sas}"
def put(u, data=None, headers={}):
    urllib.request.urlopen(urllib.request.Request(u, data=data, method="PUT", headers=headers), timeout=300).read()
parts = dest.split("/")[:-1]
for i in range(1, len(parts) + 1):
    try: put(url("/".join(parts[:i]), "restype=directory"))
    except urllib.error.HTTPError as e:
        if e.code != 409: raise
size = os.path.getsize(src)
put(url(dest), headers={"x-ms-type": "file", "x-ms-content-length": str(size), "x-ms-version": "2021-06-08"})
with open(src, "rb") as f:
    off = 0
    while b := f.read(4 << 20):
        put(url(dest, "comp=range"), b, {"x-ms-write": "update", "x-ms-range": f"bytes={off}-{off + len(b) - 1}", "x-ms-version": "2021-06-08"})
        off += len(b)
print(f"置いた: {dest}({size} バイト)")
PY
SH
  } | "$(dirname "$0")/run.sh"
  ;;
snap)   # 送り手の状態(残高)の写しを取る。残高を外から直すときの時刻 T(fn rebase、--rebase-base)
  files copy opsim-state state.bin rebase/base.bin
  files copy opsim-state state.json rebase/base.json
  files get opsim-state rebase/base.json | python3 -c 'import json,sys,datetime;t=json.load(sys.stdin)["time"];print("T:",int(t),datetime.datetime.fromtimestamp(int(t),datetime.UTC).isoformat())'
  ;;
ls)   # 共有の中を見る(大きさと更新時刻)
  case "${2:-}" in /data|/data/*) SHARE=opsim-data ;; /state|/state/*) SHARE=opsim-state ;; *) echo "使い方: $0 ls </data/… | /state/…>" >&2; exit 2 ;; esac
  P=${2#/${SHARE#opsim-}}; files ls "$SHARE" "${P#/}"
  ;;
upload)
  [ $# -eq 3 ] || { echo "使い方: $0 upload <手元のファイルかディレクトリ> </data/… | /state/…(置く先の名前)>" >&2; exit 2; }
  case "$3" in /data|/data/*) SHARE=opsim-data ;; /state|/state/*) SHARE=opsim-state ;; *) echo "置き場は /data か /state" >&2; exit 2 ;; esac
  files put "$SHARE" "$2" "${3#/${SHARE#opsim-}}"
  ;;
up)
  [ -n "${2:-}" ] || { echo "使い方: $0 up <イメージのタグ> [追加の引数…]" >&2; exit 2; }
  RIP=$(receiver_ip)
  # 世界(world.json)と、過去の14日の終わりの状態(live_state.json、live_state.bin)は /data。続きの状態は /state
  W=$(workload "$2" opsim-engine live --world /data/world.json --init /data --state /state --kafka "$RIP:29092" \
    --ocs "http://$RIP:8090" --inbox "sftp://opsim@$RIP:2222/inbox" --landing "sftp://opsim@$RIP:2222/landing" --inbox-key /secrets/sftp-key \
    --known-hosts /secrets/known_hosts --report-every 60 "${@:3}")
  BODY=$(W=$W python3 - "$LOC" "/subscriptions/$SUB$ENV" "/subscriptions/$SUB$MI" <<'PY'
import json, os, sys
loc, env, mi = sys.argv[1:4]
w = json.loads(os.environ["W"])
print(json.dumps({
    "location": loc,
    "identity": {"type": "UserAssigned", "userAssignedIdentities": {mi: {}}},
    "properties": {
        "environmentId": env, "workloadProfileName": "Consumption",
        "configuration": {"activeRevisionsMode": "Single", "registries": w["registries"], "secrets": w["secrets"]},
        "template": {"containers": [w["container"]], "volumes": w["volumes"],
                     "scale": {"minReplicas": 1, "maxReplicas": 1}},   # 1台だけ(状態 /state を持つのは1つ)
    },
}))
PY
)
  "$ARM" PUT "$APP?$APPV" "$BODY" >/dev/null
  wait_ok "$APP" "$APPV"
  if [ "$("$ARM" GET "$APP?$APPV" | field properties.runningStatus)" = Stopped ]; then
    "$ARM" POST "$APP/start?$APPV" >/dev/null
    wait_ok "$APP" "$APPV"
  fi
  "$ARM" GET "$APP?$APPV" | python3 -c '
import json, sys
p = json.load(sys.stdin)["properties"]
print("起こした:", p["latestRevisionName"], p.get("runningStatus"), p["template"]["containers"][0]["image"])'
  ;;
operator)   # 通信会社の側の操作ページ(障害を起こす・止める、流量を変える。opsim.operator)を起こす・入れ替える
  [ -n "${2:-}" ] || { echo "使い方: $0 operator <イメージのタグ>" >&2; exit 2; }
  # 合言葉: 無ければ作って金庫へ(出さない)。読むのは Azure portal の金庫の opsim-operator-password
  KV_URL=$KV_URL KV_TOKEN=$("$ARM" token https://vault.azure.net/.default) python3 - <<'PY'
import os, secrets, time, requests
h = {"Authorization": "Bearer " + os.environ["KV_TOKEN"]}
u = os.environ["KV_URL"] + "/secrets/opsim-operator-password?api-version=7.4"
if requests.get(u, headers=h, timeout=30).status_code == 404:
    for _ in range(30):
        r = requests.put(u, json={"value": secrets.token_urlsafe(18)}, headers=h, timeout=30)
        if r.status_code != 403: break
        time.sleep(10)
    r.raise_for_status()
    print("合言葉を作った(金庫 opsim-operator-password。表示しない)")
PY
  OPAPP="$RG/providers/Microsoft.App/containerApps/opsim-operator"
  BODY=$(IMAGE="$ACR_NAME.azurecr.io/opsim-simulator:$2" KV_URL=$KV_URL python3 - "$LOC" "/subscriptions/$SUB$ENV" "/subscriptions/$SUB$MI" <<'PY'
import json, os, sys
loc, env, mi = sys.argv[1:4]
img = os.environ["IMAGE"]
print(json.dumps({
    "location": loc,
    "identity": {"type": "UserAssigned", "userAssignedIdentities": {mi: {}}},
    "properties": {
        "environmentId": env, "workloadProfileName": "Consumption",
        "configuration": {
            "activeRevisionsMode": "Single",
            "registries": [{"server": img.split("/")[0], "identity": mi}],
            "secrets": [{"name": "operator-password", "keyVaultUrl": os.environ["KV_URL"] + "/secrets/opsim-operator-password", "identity": mi}],
            # 環境は VNet の中だけ。受ける側の VM の caddy が /carrier/ をここへ渡す(VNet の中の HTTP)
            "ingress": {"external": True, "targetPort": 8000, "transport": "http", "allowInsecure": True},
        },
        "template": {
            "containers": [{
                "name": "operator", "image": img,
                "command": ["uvicorn"], "args": ["opsim.operator:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"],
                "env": [{"name": "OPSIM_LIVE_STATE", "value": "/state"},
                        {"name": "OPSIM_OPERATOR_PASSWORD_FILE", "value": "/secrets/operator-password"}],
                "resources": {"cpu": 0.25, "memory": "0.5Gi"},
                "volumeMounts": [{"volumeName": "state", "mountPath": "/state"}, {"volumeName": "secrets", "mountPath": "/secrets"}],
                "probes": [{"type": "Readiness", "httpGet": {"path": "/carrier/health", "port": 8000}}],
            }],
            "volumes": [{"name": "state", "storageType": "AzureFile", "storageName": "opsim-state"},
                        {"name": "secrets", "storageType": "Secret", "secrets": [{"secretRef": "operator-password", "path": "operator-password"}]}],
            "scale": {"minReplicas": 1, "maxReplicas": 1},
        },
    },
}))
PY
)
  "$ARM" PUT "$OPAPP?$APPV" "$BODY" >/dev/null
  wait_ok "$OPAPP" "$APPV"
  "$ARM" GET "$OPAPP?$APPV" | python3 -c '
import json, sys
p = json.load(sys.stdin)["properties"]
print("起こした:", p["latestRevisionName"], p.get("runningStatus"), p["template"]["containers"][0]["image"])
print("VNet の中の名前:", p["configuration"]["ingress"]["fqdn"])'
  ;;
down)
  "$ARM" POST "$APP/stop?$APPV" >/dev/null
  wait_ok "$APP" "$APPV"
  echo "止めた: opsim-sender(up で起こし直す)"
  ;;
job)
  [ -n "${3:-}" ] || { echo "使い方: $0 job <イメージのタグ> <コマンド…>" >&2; exit 2; }
  W=$(workload "$2" "${@:3}")
  BODY=$(W=$W python3 - "$LOC" "/subscriptions/$SUB$ENV" "/subscriptions/$SUB$MI" "$JOB_TIMEOUT" "$JOB_PARALLELISM" <<'PY'
import json, os, sys
loc, env, mi, timeout, par = sys.argv[1:6]
w = json.loads(os.environ["W"])
print(json.dumps({
    "location": loc,
    "identity": {"type": "UserAssigned", "userAssignedIdentities": {mi: {}}},
    "properties": {
        "environmentId": env, "workloadProfileName": "Consumption",
        "configuration": {"triggerType": "Manual", "replicaTimeout": int(timeout), "replicaRetryLimit": 0,
                          "manualTriggerConfig": {"parallelism": int(par), "replicaCompletionCount": int(par)},
                          "registries": w["registries"], "secrets": w["secrets"]},
        "template": {"containers": [w["container"]], "volumes": w["volumes"]},
    },
}))
PY
)
  "$ARM" PUT "$JOB?$APPV" "$BODY" >/dev/null
  wait_ok "$JOB" "$APPV"
  echo "走らせた: $("$ARM" POST "$JOB/start?$APPV" | field name)"
  ;;
inject)   # 障害の指示(opsim.inject の引数そのまま)。送り手と同じ状態の共有(/state)に書く短いジョブを走らせ、出力を出す
  shift
  TAGNOW=$("$ARM" GET "$APP?$APPV" | python3 -c 'import json,sys; print(json.load(sys.stdin)["properties"]["template"]["containers"][0]["image"].rsplit(":",1)[1])')
  ARGS=$(printf ' %q' "$@")
  NAME=$(JOB_NAME=opsim-inject SENDER_CPU=0.5 SENDER_MEMORY=1Gi "$0" job "$TAGNOW" sh -c \
    "OPSIM_LIVE_STATE=/state KAFKA_BOOTSTRAP=$(receiver_ip):29092 python -m opsim.inject$ARGS" | sed -n 's/^走らせた: //p')
  JOB_NAME=opsim-inject "$0" job-wait "$NAME" >/dev/null || true
  # ログストリームの行から、コマンド自身の出力だけを出す(「<時刻> stdout F <本文>」の本文)
  JOB_NAME=opsim-inject LOG_WAIT=5 "$0" logs job "$NAME" 50 | sed -n 's/^[^ ]* std\(out\|err\) F //p'
  ;;
job-wait)   # 最後の(か、名前を渡した)ジョブの実行が終わるまで待つ。失敗なら 1 で終わる
  EXEC=${2:-$("$ARM" GET "$JOB/executions?$APPV" | python3 -c '
import json, sys
print(max(json.load(sys.stdin)["value"], key=lambda x: x["properties"].get("startTime") or "")["name"])')}
  while :; do
    st=$("$ARM" GET "$JOB/executions/$EXEC?$APPV" | field properties.status || true)
    case "$st" in Succeeded) echo "$EXEC: $st"; break ;; Failed|Stopped|Degraded) echo "$EXEC: $st" >&2; exit 1 ;; esac
    sleep 20
  done
  ;;
job-status)
  "$ARM" GET "$JOB/executions?$APPV" | python3 -c '
import json, sys
for x in sorted(json.load(sys.stdin)["value"], key=lambda x: x["properties"].get("startTime") or "")[-10:]:
    p = x["properties"]
    print(x["name"], p.get("status"), p.get("startTime"), p.get("endTime") or "")'
  ;;
logs)
  if [ "${2:-}" = job ]; then
    EXEC=${3:-$("$ARM" GET "$JOB/executions?$APPV" | python3 -c '
import json, sys
print(max(json.load(sys.stdin)["value"], key=lambda x: x["properties"].get("startTime") or "")["name"])')}
    logstream "$JOB/getAuthToken" "$JOB/executions/$EXEC" "${4:-100}"
  else
    REV=$("$ARM" GET "$APP?$APPV" | field properties.latestRevisionName)
    logstream "$APP/getAuthToken" "$APP/revisions/$REV" "${2:-100}"
  fi
  ;;
status)
  "$ARM" GET "$RG/resources" | python3 -c '
import json, sys
for r in json.load(sys.stdin)["value"]:
    if r["name"].startswith("opsim"): print(r["type"], r["name"])'
  "$ARM" GET "$APP?$APPV" 2>/dev/null | python3 -c '
import json, sys
p = json.load(sys.stdin)["properties"]
c = p["template"]["containers"][0]
print("送り手:", p.get("runningStatus"), p.get("latestRevisionName"), c["image"], c["resources"]["cpu"], c["resources"]["memory"])' || echo "送り手: なし"
  ;;
delete)
  "$ARM" DELETE "$APP?$APPV" >/dev/null 2>&1 || true
  "$ARM" DELETE "$JOB?$APPV" >/dev/null 2>&1 || true
  "$ARM" DELETE "$BUILDJOB?$APPV" >/dev/null 2>&1 || true
  gone "$APP" "$APPV"
  gone "$JOB" "$APPV"
  gone "$BUILDJOB" "$APPV"
  "$ARM" DELETE "$ENV?$APPV" >/dev/null 2>&1 || true
  gone "$ENV" "$APPV" 180
  # 環境が消えても、サブネットの委任の結び付きが外れるまで少しかかる
  for _ in $(seq 1 60); do "$ARM" DELETE "$SUBNET?$NETV" >/dev/null 2>&1 && break; sleep 20; done
  "$ARM" DELETE "$ACR?$ACRV" >/dev/null 2>&1 || true
  "$ARM" DELETE "$ST?$STV" >/dev/null 2>&1 || true
  "$ARM" DELETE "$MI?$MIV" >/dev/null 2>&1 || true
  # 金庫は消しても名前が 7 日残るので、すぐ消し切る
  "$ARM" DELETE "$KV?$KVV" >/dev/null 2>&1 || true
  "$ARM" POST "/providers/Microsoft.KeyVault/locations/$LOC/deletedVaults/$KV_NAME/purge?$KVV" >/dev/null 2>&1 || true
  echo "消した: opsim-sender、opsim-history、opsim-build、opsim-env、サブネット opsim-aca、$ACR_NAME、$ST_NAME、opsim-sender-id、$KV_NAME"
  echo "受ける側に戻すなら、VM の data/runtime/sftp/authorized_keys を消して deploy.sh する"
  ;;
*)
  sed -n '3,16p' "$0" >&2
  exit 2
  ;;
esac
