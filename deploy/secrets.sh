#!/usr/bin/env bash
# コンテナ用の鍵とパスワードを .secrets/ に作る。既にあるものは作り直さない。値は表示しない。
# anthropic.key は空で作る。LLM を使うなら、本人が API キーをこのファイルに書く(リポジトリには入らない)。
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p .secrets && chmod 700 .secrets 2>/dev/null || true
gen() { [ -s ".secrets/$1" ] || python3 -c "import secrets,sys; sys.stdout.write(secrets.token_hex(32))" > ".secrets/$1"; }
for f in mask.key vault.key jwt.key vault-service.token pg.password vault-pg.password; do gen "$f"; done
[ -e .secrets/anthropic.key ] || : > .secrets/anthropic.key
chmod 600 .secrets/* 2>/dev/null || true
echo "鍵を .secrets/ に用意した(中身は表示しない)。"
