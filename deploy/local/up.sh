#!/usr/bin/env bash
# この PC で全部を順に起こす(コンテナなし)。使い方: deploy/local/up.sh start|stop|status|reset
#   start  Kafka → PostgreSQL → 利用者の種 → 課金システムの代役 → 文書の取り込み → Flink → API・取り込み・検知
#   stop   逆順に止める
#   reset  止めて、data/runtime(Kafka、PostgreSQL、置き場、索引、チェックポイント)を消す
# 記録を流すのは別: (cd simulator && uv run python -m opsim.emit --bootstrap localhost:9092 --max)
set -euo pipefail
cd "$(dirname "$0")/../.."
ROOT="$(pwd)"
RT="$ROOT/data/runtime"
SEC="$ROOT/.secrets"
mkdir -p "$RT/logs" "$SEC"

W() { case "$(uname -s)" in MINGW*|MSYS*|CYGWIN*) cygpath -m "$1" ;; *) echo "$1" ;; esac; }

export KAFKA_BOOTSTRAP="${KAFKA_BOOTSTRAP:-localhost:9092}"
export MASK_KEY_FILE="$(W "$SEC/mask.key")"
export VAULT_KEY_FILE="$(W "$SEC/vault.key")"
export JWT_KEY_FILE="$(W "$SEC/jwt.key")"
export LANDING_DIR="$(W "$ROOT/data/landing")"
export REF_DIR="$(W "$ROOT/data/landing/ref")"
export ANALYTICS_URL="duckdb:///$(W "$RT/ra.duckdb")"
export QDRANT_URL="local:///$(W "$RT/qdrant")"
export OCS_URL="http://127.0.0.1:8090"
export OPSIM_DATA_DIR="$(W "$ROOT/data/generated")"
export OPSIM_OCS_DB="$(W "$RT/ocs_state.sqlite")"
export STATE_BACKEND="${STATE_BACKEND:-hashmap}"   # この PC では RocksDB の DLL が読めない
export PYTHONUTF8=1

bg() {  # bg <名前> <作業ディレクトリ> <コマンド…>
  local name="$1" dir="$2"; shift 2
  (cd "$dir" && exec "$@") > "$RT/logs/$name.log" 2>&1 &
  echo $! > "$RT/$name.pid"
}
halt() {
  local f="$RT/$1.pid"
  [ -f "$f" ] || return 0
  local pid; pid="$(cat "$f")"
  case "$(uname -s)" in
    MINGW*|MSYS*|CYGWIN*)
      local wpid; wpid="$(cat "/proc/$pid/winpid" 2>/dev/null || true)"
      [ -n "$wpid" ] && taskkill //PID "$wpid" //T //F >/dev/null 2>&1 || kill "$pid" 2>/dev/null || true ;;
    *) kill "$pid" 2>/dev/null || true ;;
  esac
  rm -f "$f"
}
wait_for() {  # wait_for <説明> <秒> <コマンド…>
  local what="$1" secs="$2"; shift 2
  for _ in $(seq 1 "$secs"); do "$@" >/dev/null 2>&1 && return 0; sleep 1; done
  echo "$what: 起動を確認できなかった。$RT/logs を見ること" >&2; return 1
}
load_pg_env() { set -a; . "$RT/pg.env"; set +a; }

case "${1:-}" in
  start)
    for k in mask vault jwt; do   # 鍵はこの PC の中だけで作り、表示しない
      [ -s "$SEC/$k.key" ] || python -c "import secrets,sys; sys.stdout.write(secrets.token_hex(32))" > "$SEC/$k.key"
    done
    deploy/local/kafka.sh start
    bg pg "$ROOT/services" uv run python "$(W "$ROOT/deploy/local/pg.py")"
    wait_for postgres 120 test -s "$RT/pg.env"
    load_pg_env
    [ -s "$SEC/demo-users.json" ] && (cd services && uv run python -c "
import os, psycopg
with psycopg.connect(os.environ['PG_DSN']) as c:
    raise SystemExit(0 if c.execute('select count(*) from app_user').fetchone()[0] else 1)") \
      || (cd services && uv run python -m racopilot.auth.seed)
    bg ocs "$ROOT/simulator" uv run uvicorn opsim.ocs:app --host 127.0.0.1 --port 8090 --log-level warning
    wait_for ocs 60 curl -fsS "$OCS_URL/health"
    (cd services && uv run python -m racopilot.docintake) 2>&1 | tail -5
    bg flink "$ROOT" bash pipeline/run-local.sh
    bg api "$ROOT/services" uv run python -m racopilot.local
    wait_for api 120 curl -fsS http://127.0.0.1:8080/health
    echo "起動した。画面の向き先は http://127.0.0.1:8080" ;;
  stop)
    for n in api flink ocs pg; do halt "$n"; done
    deploy/local/kafka.sh stop ;;
  status)
    for n in kafka pg ocs flink api; do
      if [ -f "$RT/$n.pid" ] && kill -0 "$(cat "$RT/$n.pid")" 2>/dev/null; then echo "$n: 動いている"; else echo "$n: 止まっている"; fi
    done ;;
  reset)
    "$0" stop; sleep 3
    rm -rf "$RT/kafka" "$RT/pg" "$RT/qdrant" "$RT/flink" "$RT/logs" "$RT"/ra.duckdb* "$RT/ocs_state.sqlite" "$RT/pg.env"
    echo "data/runtime を消した" ;;
  *) echo "使い方: $0 start|stop|status|reset" >&2; exit 2 ;;
esac
