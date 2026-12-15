#!/usr/bin/env bash
# 開発用のコンテナで、作業の初めに流す(クラウドのコンテナでは SessionStart のフックが流す)。何度流しても同じ結果になる。
#   - Docker のデーモンを、止まっていれば起こす
#   - テスト用の PostgreSQL(127.0.0.1:15432)と ClickHouse(127.0.0.1:18123)を、deploy/compose.yaml の
#     postgres・clickhouse・clickhouse-keeper のまま(VM と同じイメージ・設定)起こす。ポートは dev/compose.test.yaml で開ける
# 標準出力には export の行だけを出す。使い方: eval "$(dev/up.sh)"
# イメージの取得は Docker Hub にログインした扱いで行う(クラウドの環境のネットワークの秘密が auth.docker.io に鍵を付ける。
# 共有の出口からの名前なしの取得は、回数の上限で断られる)。root で流す。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
log() { printf '[up] %s\n' "$*" >&2; }

if docker info >/dev/null 2>&1; then
  log "Docker は動いている"
else
  log "Docker のデーモンを起こす(記録は /var/log/dockerd.log)"
  setsid nohup dockerd >/var/log/dockerd.log 2>&1 < /dev/null &
  for _ in $(seq 60); do docker info >/dev/null 2>&1 && break; sleep 0.5; done
  docker info >/dev/null 2>&1 || { log "Docker が起きない(/var/log/dockerd.log)"; exit 1; }
fi

bash "$ROOT/deploy/secrets.sh" >/dev/null   # compose が読む .secrets/(無いものだけ作る)
log "PostgreSQL・ClickHouse を起こす(docker compose。初回はイメージを取る)"
DEV_NOFILE="$(ulimit -Hn)" docker compose -p racopilot-test -f "$ROOT/deploy/compose.yaml" -f "$ROOT/dev/compose.test.yaml" \
  up -d --wait --quiet-pull postgres clickhouse >&2

echo "export TEST_POSTGRES_URL=postgresql://ra:$(cat "$ROOT/.secrets/pg.password")@127.0.0.1:15432/postgres"
echo "export TEST_CLICKHOUSE_URL=clickhouse://default@127.0.0.1:18123"
