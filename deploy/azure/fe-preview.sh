#!/usr/bin/env bash
# 画面(console)の確認用の置き場に、作業中の画面を載せる。VM には触らない。
#
#   deploy/azure/fe-preview.sh
#
# - 置き場は Azure のストレージの静的サイト(アカウント FE_ACCOUNT、既定 examplefrontend、example-rg)。
#   画面は https://<アカウント>.z29.web.core.windows.net/ で開く。
# - 画面は、画面の確かめ用の環境の API(API_BASE、既定 https://ui.example.com/api/v1、ui-env.sh)
#   を呼ぶ。計測に使う VM の API は呼ばない(確かめの操作が、計測の数字と DB を汚さないように)。
#   API は、この置き場のオリジンからの呼び出しを CONSOLE_ORIGINS で受け付ける(ui-env.sh が VM の ~/capstone.env に書く)。
# - 手元の作業中のファイルをそのままビルドする(コミットも push も要らない)。
# - 作業中(push 前)の画面を、本当のサーバーで確かめるための置き場。nginx が付ける安全のためのヘッダー(CSP など)は付かない。
#   push 済みの画面は、確かめ用の環境の画面そのもの(https://ui.example.com)で見る。デモと提出は VM の画面を使う。
# - 書き込みには、ARM で取った短い期限(1 時間)のアカウントの SAS を使う。
set -euo pipefail

ACCOUNT=${FE_ACCOUNT:-examplefrontend}
RG=${AZ_RG:-example-rg}
API_BASE=${API_BASE:-https://ui.example.com/api/v1}
ROOT=$(git rev-parse --show-toplevel)
ARM="$ROOT/deploy/azure/arm.sh"
BLOB="https://$ACCOUNT.blob.core.windows.net"

# 1. ビルド(作業中のファイルのまま)
OUT=$(mktemp -d)
trap 'rm -rf "$OUT"' EXIT
(cd "$ROOT/console" && VITE_API_BASE="$API_BASE" VITE_FIXTURES=0 npx vite build --outDir "$OUT" --emptyOutDir --logLevel warn)

# 2. 書き込み用の SAS(1 時間)
EXPIRY=$(date -u -d '+1 hour' +%Y-%m-%dT%H:%M:%SZ)
SAS=$("$ARM" POST "/resourceGroups/$RG/providers/Microsoft.Storage/storageAccounts/$ACCOUNT/ListAccountSas?api-version=2023-05-01" \
  "{\"signedServices\":\"b\",\"signedResourceTypes\":\"sco\",\"signedPermission\":\"rwdlc\",\"signedProtocol\":\"https\",\"signedExpiry\":\"$EXPIRY\"}" |
  python3 -c 'import json,sys; print(json.load(sys.stdin)["accountSasToken"])')

# 3. 静的サイトを有効にする(何度流しても同じ)。知らない道は index.html に返す(画面は # で道を持つので、念のため)
curl -sS --fail-with-body -X PUT "$BLOB/?restype=service&comp=properties&$SAS" -H 'x-ms-version: 2023-11-03' \
  -H 'Content-Type: application/xml' --data-binary \
  '<?xml version="1.0" encoding="utf-8"?><StorageServiceProperties><StaticWebsite><Enabled>true</Enabled><IndexDocument>index.html</IndexDocument><ErrorDocument404Path>index.html</ErrorDocument404Path></StaticWebsite></StorageServiceProperties>'

# 4. 上げる。index.html は最後に上げ、キャッシュさせない(古い画面が残らないように)
type_of() {
  case "$1" in
    *.html) echo 'text/html; charset=utf-8' ;; *.js) echo 'text/javascript; charset=utf-8' ;;
    *.css) echo 'text/css; charset=utf-8' ;; *.svg) echo 'image/svg+xml' ;; *.png) echo 'image/png' ;;
    *.json) echo 'application/json' ;; *) echo 'application/octet-stream' ;;
  esac
}
put() {
  local rel=$1 cache=$2
  curl -sS --fail-with-body -X PUT "$BLOB/\$web/$rel?$SAS" -H 'x-ms-version: 2023-11-03' -H 'x-ms-blob-type: BlockBlob' \
    -H "x-ms-blob-content-type: $(type_of "$rel")" -H "x-ms-blob-cache-control: $cache" --data-binary "@$OUT/$rel" -o /dev/null
}
mapfile -t FILES < <(cd "$OUT" && find . -type f ! -name index.html | sed 's|^\./||' | sort)
for f in "${FILES[@]}"; do put "$f" 'public, max-age=31536000, immutable'; done
put index.html 'no-cache'

# 5. 新しいビルドに無い古いファイルを消す
KEEP=$(printf '%s\n' index.html "${FILES[@]}")
curl -sS --fail-with-body "$BLOB/\$web?restype=container&comp=list&$SAS" -H 'x-ms-version: 2023-11-03' |
  python3 -c 'import re,sys; print("\n".join(re.findall(r"<Name>([^<]+)</Name>", sys.stdin.read())))' |
  while read -r name; do
    grep -qxF "$name" <<< "$KEEP" || curl -sS --fail-with-body -X DELETE "$BLOB/\$web/$name?$SAS" -H 'x-ms-version: 2023-11-03' -o /dev/null
  done

echo "載せた: https://$ACCOUNT.z29.web.core.windows.net/  (API: $API_BASE、$(git -C "$ROOT" rev-parse --short HEAD)$(git -C "$ROOT" diff --quiet HEAD -- console || echo ' + 作業中の変更'))"
