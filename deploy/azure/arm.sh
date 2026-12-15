#!/usr/bin/env bash
# Azure の管理 API(ARM)を呼ぶ。人のログインも az も要らない。
#
#   deploy/azure/arm.sh <GET|POST|PUT|PATCH|DELETE> <パス(/subscriptions/... か、サブスクリプションより下の /resourceGroups/...)> [本文の JSON]
#   deploy/azure/arm.sh token [スコープ]   # トークンだけを出す(ほかのツールに渡すとき。既定は ARM。
#                                          # Key Vault の中身なら https://vault.azure.net/.default)
#
# - 入るのはサービスプリンシパル example-vm-deployer(サブスクリプションの所有者)。秘密はどのセッションにも無い。
#   クラウドの環境のネットワークの秘密として login.microsoftonline.com に保存してあり、通信の段階で Basic 認証の
#   ヘッダーとして付く。だから、ここではアプリの ID もシークレットも送らない(README.md)。GitHub Actions だけは例外(下の AUTH)。
# - パスに api-version が無ければ AZ_API_VERSION(既定 2024-07-01)を付ける。
# - 応答の本文をそのまま出す。HTTP の状態が 2xx でなければ、本文を標準エラーに出して止まる。
set -euo pipefail

TENANT=${AZURE_TENANT_ID:-00000000-0000-0000-0000-000000000000}
SUB=${AZURE_SUBSCRIPTION_ID:-00000000-0000-0000-0000-000000000000}

# GitHub Actions では、プロキシが付ける代わりに、秘密 AZURE_CLIENT_ID と AZURE_CLIENT_SECRET を同じ Basic 認証で送る
AUTH=()
if [ -n "${AZURE_CLIENT_ID:-}" ]; then AUTH=(-u "$AZURE_CLIENT_ID:${AZURE_CLIENT_SECRET:?}"); fi

token() {
  curl -sS --fail-with-body "${AUTH[@]}" -d grant_type=client_credentials -d "scope=${1:-https://management.azure.com/.default}" \
    "https://login.microsoftonline.com/$TENANT/oauth2/v2.0/token" |
    python3 -c 'import json,sys; print(json.load(sys.stdin)["access_token"])'
}

if [ "${1:-}" = token ]; then token "${2:-}"; exit; fi

METHOD=${1:?GET などを渡す}
P=${2:?パスを渡す}
BODY=${3:-}
case "$P" in /subscriptions/*) ;; *) P="/subscriptions/$SUB$P" ;; esac
case "$P" in *api-version=*) ;; *\?*) P="$P&api-version=${AZ_API_VERSION:-2024-07-01}" ;; *) P="$P?api-version=${AZ_API_VERSION:-2024-07-01}" ;; esac

ARGS=(-sS -X "$METHOD" -H "Authorization: Bearer $(token)" -w '\n%{http_code}')
if [ -n "$BODY" ]; then ARGS+=(-H 'Content-Type: application/json' --data-binary "$BODY")
elif [ "$METHOD" = POST ]; then ARGS+=(-H 'Content-Length: 0'); fi   # 本文の無い POST(listKeys など)も長さが要る
OUT=$(curl "${ARGS[@]}" "https://management.azure.com$P")
CODE=${OUT##*$'\n'}
OUT=${OUT%$'\n'*}
if [ "${CODE:0:1}" != 2 ]; then echo "$OUT" >&2; echo "HTTP $CODE" >&2; exit 1; fi
echo "$OUT"
