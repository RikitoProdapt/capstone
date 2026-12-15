#!/usr/bin/env bash
# PR の関門(.github/workflows/pr-gates.yml)が、ランナーの中に試験用の環境を起こし、縮小版のデータセットを流して、
# 検知が落ち着くまで待つ。手順は VM の作り直し(deploy/azure/rebuild.sh)と同じで、送り手を Container Apps ではなく
# この場で1回だけ動かすところだけが違う。終わると AI 品質の関門(racopilot.evalset)が 127.0.0.1:8080 に聞ける。
#
#   ci/pr_stack.sh            # リポジトリの直下で。data/ と .secrets/ をこの場に作る
#
# 量(環境変数): SCALE(加入者と苦情の倍率、既定 0.2)、PEAK_RATE(週でいちばん多い時間の毎秒の件数、既定 0.3)。
# 待つ上限: SETTLE_TIMEOUT 秒(既定 3600)。届けた分を読む側が読み切り、Kafka の ra.* が増えなくなったら「落ち着いた」とする。
set -euo pipefail
cd "$(dirname "$0")/.."
SCALE=${SCALE:-0.2}
PEAK_RATE=${PEAK_RATE:-0.3}
SETTLE_TIMEOUT=${SETTLE_TIMEOUT:-3600}
export COMPOSE_FILE=${COMPOSE_FILE:-deploy/compose.yaml}   # 手元で別のイメージを使うときは、上書きのファイルを : で足す
C="docker compose"
GEN="python -m opsim.generate --seed 7 --scale $SCALE --out /data/generated --landing /data/landing --raw /app/data/raw --derived /app/data/derived"
say() { echo "$(date -u +%H:%M:%S) $*"; }
sim() { $C run --rm --no-deps -v "$PWD/data:/data" --entrypoint sh ocs -c "$1"; }   # 送り手のイメージで1回流す

say "1. 受ける側を起こす(OCS の代役は、初期状態ができてから)"
bash deploy/secrets.sh
mkdir -p data/runtime/inbox data/runtime/rejected data/generated data/landing/ref
$C up -d --wait --scale ocs=0

say "2. 世界、台帳、参照表、タリフの文書を作る"
sim "$GEN --phase prepare --peak-rate $PEAK_RATE"

say "3. seed と docintake(台帳とタリフを先に。料金の検査がタリフを要る)"
$C --profile jobs run --rm seed
$C --profile jobs run --rm docintake

say "4. 過去の期間を作り、受け口と Kafka に届ける"
sim "python -m opsim.generate --phase history --out /data/generated --inbox /data/runtime/inbox --kafka kafka:9092 --max-backlog 2000"

say "5. 苦情、正解、OCS の初期状態を作る → docintake(苦情)、OCS の代役を起こす"
sim "$GEN --phase finish"
$C --profile jobs run --rm docintake
$C up -d --wait ocs

say "6. 検知が落ち着くまで待つ"
lag() {   # 読む側(loader)の遅れと、読む先の終わりの位置の合計
  $C exec -T kafka /opt/kafka/bin/kafka-consumer-groups.sh --bootstrap-server localhost:9092 --describe \
    --group racopilot-loader 2>/dev/null | awk '$5 ~ /^[0-9]+$/ {end += $5; lag += $6} END {print lag + 0, end + 0}'
}
deadline=$((SECONDS + SETTLE_TIMEOUT)); last=""; still=0
while :; do
  inbox=$(find data/runtime/inbox -type f | wc -l)
  read -r behind end < <(lag)
  say "   inbox $inbox 件、loader の遅れ $behind、ra.* の終わり $end"
  if [ "$inbox" -eq 0 ] && [ "$behind" -eq 0 ] && [ "$end" = "$last" ]; then still=$((still + 1)); else still=0; fi
  [ "$still" -ge 3 ] && break   # 30秒おきに3回続けて動かない
  last=$end
  if [ "$SECONDS" -ge "$deadline" ]; then say "落ち着かない(${SETTLE_TIMEOUT}秒)"; $C ps; exit 1; fi
  sleep 30
done
# 部品が落ちていても Kafka は増えなくなる。動いていない部品があれば「落ち着いた」とは言わない(1回流して終わる kafka-topics は除く)
down=$($C ps -a --format '{{.Service}} {{.State}}' | awk '$1 != "kafka-topics" && $2 != "running" {print $1 "(" $2 ")"}')
if [ -n "$down" ]; then say "動いていない部品がある: $down"; exit 1; fi
python3 -c 'import json; print(json.load(open("data/generated/manifest.json"))["counts"])'
say "落ち着いた"
