#!/usr/bin/env bash
# コンテナ用の鍵とパスワードを .secrets/ に作る。既にあるものは作り直さない。値は表示しない。
# openai.key は空で作る。LLM を使うなら、本人が OpenAI の API キーをこのファイルに書く(リポジトリには入らない)。
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p .secrets && chmod 700 .secrets 2>/dev/null || true
gen() { [ -s ".secrets/$1" ] || python3 -c "import secrets,sys; sys.stdout.write(secrets.token_hex(32))" > ".secrets/$1"; }
for f in mask.key vault.key jwt.key vault-service.token pg.password vault-pg.password; do gen "$f"; done
[ -e .secrets/openai.key ] || : > .secrets/openai.key
# ディレクトリは本人だけ(700)。中のファイルは 444: コンテナの中の利用者(app、flink、postgres)は
# 番号がそれぞれ違い、compose のファイル型の secret は所有者を変えられないため。ホストの他の利用者は、
# ディレクトリに入れないので読めない。
chmod 444 .secrets/*.key .secrets/*.token .secrets/*.password 2>/dev/null || true
echo "鍵を .secrets/ に用意した(中身は表示しない)。"
