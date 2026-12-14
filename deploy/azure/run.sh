#!/usr/bin/env bash
# VM の上で台本を流し、出力を返す(Azure の run-command。SSH は使わない)。
#
#   deploy/azure/run.sh [台本のファイル(既定 標準入力)]
#
# - 台本は VM の上のファイルに置き、標準入力を切り離して流す(標準入力で渡すと、中の docker compose exec / run が
#   台本の残りを読んで食べ、後ろの行が黙って流れない)。既定は root。AS_USER=vmuser でその利用者として流す。
# - 1回の指示は最長 90 分。返る出力は、標準出力と標準エラーのそれぞれ末尾の 4KB ほど。長い出力はファイルに残す。
# - 1台の VM に同時に流せる指示は1つ。ほかのスレッドが流している間は待たされるか断られる。
# 宛先は AZ_RG(既定 example-rg)と AZ_VM(既定 example-vm)で変えられる。
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
RG=${AZ_RG:-example-rg}
NAME=${AZ_VM:-example-vm}

BODY=$(AS_USER=${AS_USER:-} python3 "$HERE/runcommand_body.py" < "${1:-/dev/stdin}")
VM="/resourceGroups/$RG/providers/Microsoft.Compute/virtualMachines/$NAME"

# 受け付けると 202 と、結果を取りに行く先(Location)が返る。終わるまでそこを見に行く
HDR=$(mktemp)
trap 'rm -f "$HDR"' EXIT
TOKEN=$("$HERE/arm.sh" token)
SUB=${AZURE_SUBSCRIPTION_ID:-00000000-0000-0000-0000-000000000000}
CODE=$(curl -sS -o /dev/null -D "$HDR" -w '%{http_code}' -X POST -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' --data-binary "$BODY" \
  "https://management.azure.com/subscriptions/$SUB$VM/runCommand?api-version=2024-07-01")
if [ "$CODE" != 202 ] && [ "$CODE" != 200 ]; then echo "run-command を受け付けなかった: HTTP $CODE" >&2; cat "$HDR" >&2; exit 1; fi
LOC=$(grep -i '^location:' "$HDR" | tr -d '\r' | cut -d' ' -f2-)
while :; do
  TOKEN=$("$HERE/arm.sh" token)
  RES=$(curl -sS -w '\n%{http_code}' -H "Authorization: Bearer $TOKEN" "$LOC")
  CODE=${RES##*$'\n'}
  RES=${RES%$'\n'*}
  [ "$CODE" = 202 ] || break
  sleep 10
done
if [ "$CODE" != 200 ]; then echo "$RES" >&2; echo "HTTP $CODE" >&2; exit 1; fi
python3 -c 'import json,sys; print(json.load(sys.stdin)["value"][0]["message"])' <<< "$RES"
