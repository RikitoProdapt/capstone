#!/usr/bin/env bash
# 開発用のコンテナに、テストと生成に要るものを入れる。動き続けるもの(サーバ)は起こさない(それは dev/up.sh)。
# 何度流しても同じ結果になる。入っているものは飛ばすので、2回目からはすぐ終わる。
# クラウドの環境のセットアップスクリプトからも、dev/up.sh からも呼ばれる。root で流す。
#
# 入れるもの:
#   - PostgreSQL と ClickHouse のプログラム。版は deploy/compose.yaml の image: から読む(VM を上げれば手元も上がる)。
#     ClickHouse は Docker Hub が名前なしの取得を断ることがあるので、イメージでなく配布元のプログラムを使う。
#   - Python の部品(services/ と simulator/ の uv sync)、Java の部品(pipeline/ の Maven)、送り手(simulator/engine)のビルド。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OPT=/opt/capstone-dev
COMPOSE="$ROOT/deploy/compose.yaml"
log() { printf '[setup] %s\n' "$*" >&2; }

pg_major() { grep -m1 -oP '^\s*image:\s*postgres:\K[0-9]+' "$COMPOSE"; }
ch_tag()   { grep -m1 -oP '^\s*image:\s*clickhouse/clickhouse-server:\K[0-9.]+' "$COMPOSE"; }

# ---------- PostgreSQL(PGDG の apt から、compose と同じ主版) ----------
install_postgres() {
  local v; v="$(pg_major)"
  if [ -x "/usr/lib/postgresql/$v/bin/postgres" ]; then log "PostgreSQL $v は入っている"; return; fi
  log "PostgreSQL $v を入れる(apt.postgresql.org)"
  local codename; codename="$(. /etc/os-release && echo "$VERSION_CODENAME")"
  install -d /usr/share/postgresql-common/pgdg /etc/postgresql-common
  curl -fsSL -o /usr/share/postgresql-common/pgdg/apt.postgresql.org.asc https://www.postgresql.org/media/keys/ACCC4CF8.asc
  echo "deb [signed-by=/usr/share/postgresql-common/pgdg/apt.postgresql.org.asc] https://apt.postgresql.org/pub/repos/apt ${codename}-pgdg main" \
    > /etc/apt/sources.list.d/pgdg.list
  # 入れたときに既定のクラスタを作って起こさせない(dev/up.sh が自分の置き場で起こす)
  grep -qs '^create_main_cluster' /etc/postgresql-common/createcluster.conf \
    || echo 'create_main_cluster = false' >> /etc/postgresql-common/createcluster.conf
  apt-get update -qq
  DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends "postgresql-$v" >/dev/null
}

# ---------- ClickHouse(配布元の tgz。compose の版 x.y.z の、いちばん新しい x.y.z.n) ----------
ch_dir() { echo "$OPT/clickhouse-$(ch_tag)"; }
install_clickhouse() {
  local tag dir url n found=""; tag="$(ch_tag)"; dir="$(ch_dir)"
  if [ -x "$dir/clickhouse" ]; then log "ClickHouse $tag は入っている"; return; fi
  for n in $(seq 1 30); do
    url="https://packages.clickhouse.com/tgz/stable/clickhouse-common-static-$tag.$n-amd64.tgz"
    if curl -fsIo /dev/null "$url"; then found="$url"; fi
  done
  [ -n "$found" ] || { log "ClickHouse $tag の配布物が packages.clickhouse.com に見つからない"; exit 1; }
  log "ClickHouse を入れる: $found"
  local tmp; tmp="$(mktemp -d)"
  curl -fsSL "$found" | tar -xz -C "$tmp"
  install -d "$dir"
  install -m 0755 "$(find "$tmp" -path '*/usr/bin/clickhouse' -type f)" "$dir/clickhouse"
  rm -rf "$tmp"
}

# ---------- 言語の部品とビルド ----------
install_python() {
  local d; for d in services simulator; do log "uv sync: $d"; (cd "$ROOT/$d" && uv sync -q); done
}
install_java() {
  log "Maven: pipeline の部品を取ってビルドする(テストの実行に要るプラグインも)"
  # テストを1つも流さずに、テストに要るもの(surefire の JUnit の部品)まで取る
  (cd "$ROOT/pipeline" && mvn -q -B install -DskipTests && mvn -q -B surefire:test -Dtest=NoSuchTest -Dsurefire.failIfNoSpecifiedTests=false >/dev/null)
}
build_engine() {
  log "cargo build --release: simulator/engine"
  cargo build --release --quiet --manifest-path "$ROOT/simulator/engine/Cargo.toml"
}

case "${1:-all}" in
  servers) install_postgres; install_clickhouse ;;
  all)     install_postgres; install_clickhouse; install_python; install_java; build_engine ;;
  *) echo "usage: $0 [all|servers]" >&2; exit 2 ;;
esac
log "done"
