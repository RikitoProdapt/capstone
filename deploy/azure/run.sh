#!/usr/bin/env bash
# VM の上でシェルスクリプトを実行し、出力を返す(Azure の Managed Run Command。ARM を HTTPS で呼ぶだけで、鍵も SSH も要らない)。
#
#   deploy/azure/run.sh [スクリプトのファイル(既定 標準入力)]
#
# - 1回ごとに VM に「run command」を1つ置いて流し、終わったら消す。ほかのスレッドが流している間でも、並べて流せる
#   (2026-12-14 に、2つを同時に置いて並んで流れることを確かめた)。並べて流すと困る作業(再デプロイ)は、
#   スクリプトの側でロック(flock)を取る(vm-deploy.sh)。
# - スクリプトは VM の上のファイルに置き、標準入力を切り離して流す(標準入力から読ませると、中の docker compose exec / run が
#   スクリプトの残りを読んで食べ、後ろの行が黙って流れない)。既定は root。AS_USER=vmuser でその利用者として流す。
# - 時間の上限は RUN_TIMEOUT 秒(既定 5400)。返る出力は、標準出力と標準エラーのそれぞれ末尾の 4KB ほど。
#   長い出力は VM の上のファイルに残す。スクリプトの終了コードを、このコマンドの終了コードにする。
# 宛先は AZ_RG(既定 example-rg)と AZ_VM(既定 example-vm)で変えられる。
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
RG=${AZ_RG:-example-rg}
NAME=${AZ_VM:-example-vm}
VM="/resourceGroups/$RG/providers/Microsoft.Compute/virtualMachines/$NAME"
API="api-version=2024-07-01"

LOC=$("$HERE/arm.sh" GET "$VM?$API" | python3 -c 'import json,sys; print(json.load(sys.stdin)["location"])')
RC="run-$(date -u +%Y%m%d%H%M%S)-$$-$RANDOM"
BODY=$(AS_USER=${AS_USER:-} RUN_LOCATION="$LOC" RUN_TIMEOUT=${RUN_TIMEOUT:-5400} python3 "$HERE/runcommand_body.py" < "${1:-/dev/stdin}")
trap '"$HERE/arm.sh" DELETE "$VM/runCommands/$RC?$API" >/dev/null 2>&1 || true' EXIT
"$HERE/arm.sh" PUT "$VM/runCommands/$RC?$API" "$BODY" >/dev/null

# 終わるまで見に行く
while :; do
  OUT=$("$HERE/arm.sh" GET "$VM/runCommands/$RC?$API&\$expand=instanceView")
  STATE=$(python3 -c 'import json,sys; print((json.load(sys.stdin)["properties"].get("instanceView") or {}).get("executionState") or "Pending")' <<< "$OUT")
  case "$STATE" in Succeeded|Failed|TimedOut|Canceled) break ;; esac
  sleep 5
done
RUN_RESULT="$OUT" python3 - "$STATE" <<'PY'
import json, os, sys
iv = json.loads(os.environ["RUN_RESULT"])["properties"]["instanceView"]
print("[stdout]")
print(iv.get("output") or "")
print("[stderr]")
print(iv.get("error") or "", file=sys.stderr)
code = iv.get("exitCode")
if sys.argv[1] != "Succeeded" or (code not in (None, 0)):
    print(f"スクリプトの終わり: {sys.argv[1]}(終了コード {code})", file=sys.stderr)
    sys.exit(code or 1)
PY
