#!/usr/bin/env bash
# 開発用のコンテナで、作業の初めに流す。止まっているものだけを起こす。何度流しても同じ結果になる。
#   - 入っていないものは dev/setup.sh で入れる(クラウドの環境のセットアップスクリプトが済ませていれば、すぐ終わる)
#   - Docker のデーモン
#   - テスト用の PostgreSQL(127.0.0.1:15432)と ClickHouse(127.0.0.1:18123)。版は deploy/compose.yaml と同じ
# 標準出力には export の行だけを出す。使い方: eval "$(dev/up.sh)"
# 置き場は /var/lib/capstone-dev(コンテナの中だけ。消してよい)。root で流す。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
STATE=/var/lib/capstone-dev
PG_PORT=15432
CH_HTTP_PORT=18123
CH_TCP_PORT=19000
log() { printf '[up] %s\n' "$*" >&2; }

"$ROOT/dev/setup.sh" servers >&2

PG_MAJOR="$(grep -m1 -oP '^\s*image:\s*postgres:\K[0-9]+' "$ROOT/deploy/compose.yaml")"
CH_TAG="$(grep -m1 -oP '^\s*image:\s*clickhouse/clickhouse-server:\K[0-9.]+' "$ROOT/deploy/compose.yaml")"

wait_for() {  # wait_for 説明 試す回数 コマンド...
  local what="$1" tries="$2"; shift 2
  for _ in $(seq "$tries"); do "$@" >/dev/null 2>&1 && return 0; sleep 0.5; done
  log "$what が起きない"; return 1
}

# ---------- Docker ----------
if docker info >/dev/null 2>&1; then
  log "Docker は動いている"
elif command -v dockerd >/dev/null; then
  log "Docker のデーモンを起こす(記録は /var/log/dockerd.log)"
  setsid nohup dockerd >/var/log/dockerd.log 2>&1 < /dev/null &
  wait_for "Docker" 60 docker info
fi

# ---------- PostgreSQL ----------
PG_BIN="/usr/lib/postgresql/$PG_MAJOR/bin"
PG_DATA="$STATE/pg$PG_MAJOR"
if "$PG_BIN/pg_isready" -q -h 127.0.0.1 -p "$PG_PORT"; then
  log "PostgreSQL $PG_MAJOR は動いている"
else
  if [ ! -s "$PG_DATA/PG_VERSION" ]; then
    install -d -o postgres -g postgres "$PG_DATA"
    runuser -u postgres -- "$PG_BIN/initdb" -D "$PG_DATA" -U postgres --auth=trust -E UTF8 --locale=C.UTF-8 >/dev/null
  fi
  log "PostgreSQL $PG_MAJOR を起こす(127.0.0.1:$PG_PORT)"
  runuser -u postgres -- "$PG_BIN/pg_ctl" -D "$PG_DATA" -l "$PG_DATA/server.log" -w start \
    -o "-p $PG_PORT -c listen_addresses=127.0.0.1 -k /tmp" >/dev/null
fi

# ---------- ClickHouse(1台。VM の keeper と複製は、テストでは使わない) ----------
CH_HOME="$STATE/clickhouse-$CH_TAG"
if curl -fs "http://127.0.0.1:$CH_HTTP_PORT/ping" >/dev/null; then
  log "ClickHouse $CH_TAG は動いている"
else
  install -d "$CH_HOME/data" "$CH_HOME/log"
  cat > "$CH_HOME/config.xml" <<EOF
<clickhouse>
    <logger><level>information</level><log>$CH_HOME/log/server.log</log><errorlog>$CH_HOME/log/error.log</errorlog></logger>
    <listen_host>127.0.0.1</listen_host>
    <http_port>$CH_HTTP_PORT</http_port>
    <tcp_port>$CH_TCP_PORT</tcp_port>
    <path>$CH_HOME/data/</path>
    <tmp_path>$CH_HOME/data/tmp/</tmp_path>
    <user_files_path>$CH_HOME/data/user_files/</user_files_path>
    <users><default><password></password><networks><ip>127.0.0.1</ip></networks><profile>default</profile><quota>default</quota><access_management>1</access_management></default></users>
    <profiles><default/></profiles>
    <quotas><default/></quotas>
</clickhouse>
EOF
  log "ClickHouse $CH_TAG を起こす(127.0.0.1:$CH_HTTP_PORT)"
  setsid nohup "/opt/capstone-dev/clickhouse-$CH_TAG/clickhouse" server --config-file="$CH_HOME/config.xml" \
    >"$CH_HOME/log/stdout.log" 2>&1 < /dev/null &
  wait_for "ClickHouse" 120 curl -fs "http://127.0.0.1:$CH_HTTP_PORT/ping"
fi

echo "export TEST_POSTGRES_URL=postgresql://postgres@127.0.0.1:$PG_PORT/postgres"
echo "export TEST_CLICKHOUSE_URL=clickhouse://default@127.0.0.1:$CH_HTTP_PORT"
