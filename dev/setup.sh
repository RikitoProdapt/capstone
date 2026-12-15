#!/usr/bin/env bash
# 開発用のコンテナに、テストと生成に要る部品を先に入れておく(クラウドの環境のセットアップスクリプトが、コンテナを作るときに流す)。
# Python の部品(services/ と simulator/ の uv sync)、Java の部品と pipeline/ のビルド(Maven)、送り手(simulator/engine)のビルド、
# deploy/compose.yaml のイメージ(取るものは取り、作るものは VM と同じ Dockerfile で作る。dev/images.sh)。
# どれも、無くても使うときに取りに行くので、これは最初の待ちを無くすためのもの。何度流しても同じ結果になる。
# テスト用の PostgreSQL と ClickHouse は、ここでは扱わない(dev/up.sh が VM と同じイメージで起こす)。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
log() { printf '[setup] %s\n' "$*" >&2; }

for d in services simulator; do log "uv sync: $d"; (cd "$ROOT/$d" && uv sync -q); done

log "Maven: pipeline の部品を取ってビルドする(テストの実行に要るプラグインも)"
# テストを1つも流さずに、テストに要るもの(surefire の JUnit の部品)まで取る
(cd "$ROOT/pipeline" && mvn -q -B install -DskipTests \
  && mvn -q -B surefire:test -Dtest=NoSuchTest -Dsurefire.failIfNoSpecifiedTests=false >/dev/null)

log "cargo build --release: simulator/engine"
cargo build --release --quiet --manifest-path "$ROOT/simulator/engine/Cargo.toml"

log "deploy/compose.yaml のイメージ(初回 約5分)"
bash "$ROOT/dev/dockerd.sh"
bash "$ROOT/dev/images.sh"

log "done"
