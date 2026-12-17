#!/usr/bin/env bash
# 開発用のコンテナで、作業の初めに流す(クラウドのコンテナでは SessionStart のフックが流す)。何度流しても同じ結果になる。
#   - Docker のデーモンを、止まっていれば起こす
#   - テスト用の PostgreSQL(127.0.0.1:15432)と ClickHouse(127.0.0.1:18123)を、deploy/compose.yaml の
#     postgres・clickhouse・clickhouse-keeper のまま(VM と同じイメージ・設定)起こす。ポートは dev/compose.test.yaml で開ける
# 標準出力には export の行だけを出す。使い方: eval "$(dev/up.sh)"
# --env を付けると、起こさずに export の行だけを出す(セッションの初めのフックが、起き終わるのを待たずに環境変数を置くため)。
# 同時に流しても一度ずつ順に動く(ロック)。フックが裏で起こしている途中に流すと、起き終わるまで待ってから返る。
# イメージの取得は Docker Hub にログインした扱いで行う(クラウドの環境のネットワークの秘密が auth.docker.io に鍵を付ける。
# 共有の出口からの名前なしの取得は、回数の上限で断られる)。root で流す。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
log() { printf '[up] %s\n' "$*" >&2; }

print_env() {
  echo "export TEST_POSTGRES_URL=postgresql://ra:$(cat "$ROOT/.secrets/pg.password")@127.0.0.1:15432/postgres"
  echo "export TEST_CLICKHOUSE_URL=clickhouse://default@127.0.0.1:18123"
}

exec 9>/run/lock/capstone-dev-up.lock
flock 9
bash "$ROOT/deploy/secrets.sh" >/dev/null   # compose が読む .secrets/(無いものだけ作る)
[ "${1:-}" = "--env" ] && { print_env; exit 0; }

bash "$ROOT/dev/dockerd.sh"
log "PostgreSQL・ClickHouse を起こす(docker compose。初回はイメージを取る)"
DEV_NOFILE="$(ulimit -Hn)" docker compose -p racopilot-test -f "$ROOT/deploy/compose.yaml" -f "$ROOT/dev/compose.test.yaml" \
  up -d --wait --quiet-pull postgres clickhouse >&2
print_env
