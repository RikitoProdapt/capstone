#!/usr/bin/env bash
# 審査前の見回り(compose の環境で): 全部の部品のログを集め、API のコンテナの中で `python -m racopilot.sweep` を流す。
#
#   ci/leak_sweep.sh            # リポジトリの直下で。COMPOSE_PROJECT_NAME、COMPOSE_FILE に従う
#
# 仕込んだ平文の値は data/generated/seeded_sensitive.json(データの生成が作る)。結果は .work/sweep/<時刻>/ に書く。
# 終わりの値: 0 = 漏れなし、1 = 漏れあり、2 = 見回れない。
set -euo pipefail
cd "$(dirname "$0")/.."
SEEDED=data/generated/seeded_sensitive.json
[ -f "$SEEDED" ] || { echo "見回れない: $SEEDED が無い" >&2; exit 2; }
OUT=.work/sweep/$(date -u +%Y%m%dT%H%M%SZ)
mkdir -p "$OUT"
export COMPOSE_FILE=${COMPOSE_FILE:-deploy/compose.yaml}   # ci/stack_up.sh と同じ(関門では、起こした段の環境変数は残らない)
C="docker compose"
$C logs --no-color > "$OUT/compose.log"
$C cp "$SEEDED" api:/tmp/seeded_sensitive.json
$C cp "$OUT/compose.log" api:/tmp/compose.log
set +e
$C exec -T api python -m racopilot.sweep --seeded /tmp/seeded_sensitive.json --logs /tmp/compose.log --out /tmp/sweep \
  | tee "$OUT/report.txt"
code=${PIPESTATUS[0]}
set -e
$C cp api:/tmp/sweep/sweep.json "$OUT/sweep.json" 2>/dev/null || true
$C exec -T -u 0 api rm -rf /tmp/seeded_sensitive.json /tmp/compose.log /tmp/sweep
rm -f "$OUT/compose.log"   # ログそのものは残さない(見回りの結果が、新しい置き場にならないように)
echo "記録: $OUT"
exit "$code"
