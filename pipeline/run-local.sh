#!/usr/bin/env bash
# intake と checks を1つの JVM に埋め込んで動かす(コンテナなし、web UI なし)。
# 使い方: pipeline/run-local.sh [--build]
#   必要な環境変数: MASK_KEY_FILE(マスク用の鍵ファイル)
#   任意: KAFKA_BOOTSTRAP(既定 localhost:9092), REF_DIR(既定 data/landing/ref),
#         CHECKPOINT_DIR(既定 data/runtime/flink/checkpoints), STATE_BACKEND(rocksdb|hashmap),
#         PIPELINE_PARALLELISM, CHECKPOINT_INTERVAL_MS, LOCAL_JOBS(intake,checks のどちらかだけにする場合)
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"
MVN="$ROOT/.tools/apache-maven-3.9.16/bin/mvn"
[ -x "$MVN" ] || MVN=mvn

if [ "${1:-}" = "--build" ] || [ ! -d "$HERE/local/target/lib" ]; then
  (cd "$HERE" && "$MVN" -q -DskipTests package)
fi

: "${MASK_KEY_FILE:?MASK_KEY_FILE(マスク用の鍵ファイル)を指定する}"
export KAFKA_BOOTSTRAP="${KAFKA_BOOTSTRAP:-localhost:9092}"
export REF_DIR="${REF_DIR:-$ROOT/data/landing/ref}"
export CHECKPOINT_DIR="${CHECKPOINT_DIR:-$ROOT/data/runtime/flink/checkpoints}"

# Windows(Git Bash)では、java に渡すクラスパスを C:/... の形と ; 区切りにする
BASE="$HERE"; SEP=':'
case "$(uname -s)" in MINGW*|MSYS*|CYGWIN*) SEP=';'; BASE="$(cygpath -m "$HERE")" ;; esac
JAR="$(ls "$BASE"/local/target/local-*.jar | head -1)"
OPENS="--add-opens=java.base/java.lang=ALL-UNNAMED --add-opens=java.base/java.lang.invoke=ALL-UNNAMED --add-opens=java.base/java.lang.reflect=ALL-UNNAMED --add-opens=java.base/java.io=ALL-UNNAMED --add-opens=java.base/java.net=ALL-UNNAMED --add-opens=java.base/java.nio=ALL-UNNAMED --add-opens=java.base/java.util=ALL-UNNAMED --add-opens=java.base/java.util.concurrent=ALL-UNNAMED --add-opens=java.base/java.util.concurrent.atomic=ALL-UNNAMED --add-opens=java.base/java.time=ALL-UNNAMED --add-opens=java.base/java.math=ALL-UNNAMED --add-opens=java.base/java.text=ALL-UNNAMED --add-opens=java.base/sun.nio.ch=ALL-UNNAMED --add-opens=java.base/sun.util.calendar=ALL-UNNAMED --add-exports=java.base/sun.net.util=ALL-UNNAMED"
# shellcheck disable=SC2086
exec java $OPENS -Xmx"${LOCAL_HEAP:-1g}" -Dfile.encoding=UTF-8 \
  -cp "$JAR$SEP$BASE/local/target/lib/*" racopilot.pipeline.local.LocalRunner
