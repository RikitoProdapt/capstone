#!/usr/bin/env bash
# リリースの関門(.github/workflows/release-gates.yml)の AI 品質のジョブが、ランナーの中に試験用の環境を起こし、課題文の目安の量のデータセットを流して、
# 検知が落ち着くまで待つ。手順は VM の作り直し(deploy/azure/rebuild.sh)と同じで、送り手を Container Apps ではなく
# この場で1回だけ動かすところだけが違う。終わると AI 品質の関門(racopilot.evalset)が 127.0.0.1:8080 に聞ける。
#
#   ci/stack_up.sh            # リポジトリの直下で。data/ と .secrets/ をこの場に作る
#
# 量(環境変数): SCALE(加入者と苦情の倍率、既定 1)、PEAK_RATE(週でいちばん多い時間の毎秒の件数、既定 0.1)。
# 既定は課題文の目安の量(加入者 約7,000、合計 約10万件)。
# 待つ上限: SETTLE_TIMEOUT 秒(既定 3600)。届けた分を読む側が読み切り、Kafka の ra.* が増えなくなったら「落ち着いた」とする。
set -euo pipefail
cd "$(dirname "$0")/.."
SCALE=${SCALE:-1}
PEAK_RATE=${PEAK_RATE:-0.1}
SETTLE_TIMEOUT=${SETTLE_TIMEOUT:-3600}
export COMPOSE_FILE=${COMPOSE_FILE:-deploy/compose.yaml}   # 手元で別のイメージを使うときは、上書きのファイルを : で足す
C="docker compose"
GEN="python -m opsim.generate --seed 7 --scale $SCALE --out /data/generated --landing /data/landing --raw /app/data/raw --derived /app/data/derived"
say() { echo "$(date -u +%H:%M:%S) $*"; }
sim() { $C run --rm --no-deps -v "$PWD/data:/data" --entrypoint sh ocs -c "$1"; }   # 送り手のイメージで1回流す

# 参照表(番号帯、セル)は、取り込みが起動のときに読む(無ければ起動しない)。だから受け側より先に作る
say "1. prepare: world, ledger, reference tables, tariff documents"
bash deploy/secrets.sh
mkdir -p data/runtime/inbox data/runtime/rejected data/generated data/landing/ref
sim "$GEN --phase prepare --peak-rate $PEAK_RATE"

# OCS の代役は、初期状態ができてから起こす
say "2. start the receiving side"
$C up -d --wait --scale ocs=0

# 台帳とタリフを先に取り込む(料金の検査がタリフを要る)
say "3. seed and docintake"
$C --profile jobs run --rm seed
$C --profile jobs run --rm docintake

say "4. history: deliver to the inbox and Kafka"
sim "python -m opsim.generate --phase history --out /data/generated --inbox /data/runtime/inbox --kafka kafka:9092 --max-backlog 2000"

# 苦情、正解、OCS の初期状態を作り、苦情を取り込み、OCS の代役を起こす
say "5. finish, docintake (complaints), start ocs"
sim "$GEN --phase finish"
$C --profile jobs run --rm docintake
$C up -d --wait ocs

say "6. wait until detection settles"
lag() {   # 読む側(loader)の遅れと、読む先の終わりの位置の合計
  $C exec -T kafka /opt/kafka/bin/kafka-consumer-groups.sh --bootstrap-server localhost:9092 --describe \
    --group racopilot-loader 2>/dev/null | awk '$5 ~ /^[0-9]+$/ {end += $5; lag += $6} END {print lag + 0, end + 0}'
}
deadline=$((SECONDS + SETTLE_TIMEOUT)); last=""; still=0
while :; do
  inbox=$(find data/runtime/inbox -type f | wc -l)
  read -r behind end < <(lag)
  say "   inbox=$inbox loader_lag=$behind ra_end=$end"
  if [ "$inbox" -eq 0 ] && [ "$behind" -eq 0 ] && [ "$end" = "$last" ]; then still=$((still + 1)); else still=0; fi
  [ "$still" -ge 3 ] && break   # 30秒おきに3回続けて動かない
  last=$end
  if [ "$SECONDS" -ge "$deadline" ]; then say "not settled within ${SETTLE_TIMEOUT}s"; $C ps; exit 1; fi
  sleep 30
done
# 部品が落ちていても Kafka は増えなくなる。動いていない部品があれば「落ち着いた」とは言わない(1回流して終わる kafka-topics、migrate、vault-migrate は除く)
down=$($C ps -a --format '{{.Service}} {{.State}}' | awk '$1 !~ /^(kafka-topics|migrate|vault-migrate)$/ && $2 != "running" {print $1 "(" $2 ")"}')
if [ -n "$down" ]; then say "services not running: $down"; exit 1; fi
python3 -c 'import json; print(json.load(open("data/generated/manifest.json"))["counts"])'
say "settled"
