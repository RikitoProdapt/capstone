#!/usr/bin/env bash
# 受ける側(example-vm)の中身を空にし、事業者側の過去の期間を作り直して届け、その続きの送り手を起こす。手元から流す。
#
#   deploy/azure/rebuild.sh <イメージのタグ>      # タグは sender-aca.sh build が出したもの
#
# **置き場・Kafka・PostgreSQL のデータを消す。本人の許可を得てから流す(CLAUDE.md)。**
#
# 量の設定(環境変数): PEAK_RATE(週でいちばん多い時間の毎秒の件数、既定 50)、SUBSCRIBERS(加入者の総数、既定は型の
# 人数)、REPLICAS(中継の装置ごとの台数、既定 1。過去づくりはこの数に分けて並べる)、FILE_RECORDS(1ファイルの記録の
# 上限、既定 200)、MAX_BACKLOG(受け口に溜まった利用ファイルがこの数を超えたら、過去づくりが待つ。既定 2000)。
#
# 事業者側(通信会社の代わり)は Container Apps、受ける側は VM。データはどれも受ける側の入り口を通る:
#   台帳・参照表・タリフの文書・苦情 → SFTP の landing/、利用記録と精算 → SFTP の inbox/、チャージとログ → Kafka、
#   OCS の代役の初期状態と評価用の正解 → SFTP の generated/。
#
# 流し始めるのに要るのは、受ける側が動いていること、参照表、料金表、送り手の設定だけ(どれも小さい)。加入者台帳は
# 本番の人数で 5,000 万行・11GB あり、取り込みに時間がかかるが、検査の流れは台帳を使わないので、流し始めた後に裏で入れる。
#
# 1. 同時に: 送り手を止めて受ける側を空にして起こす / ジョブで模擬データの元(送り手の設定・台帳・参照表・タリフの文書)を作る(台帳は別の場所に分ける)
# 2. 参照表とタリフの文書を landing/ に置き、受ける側で seed と docintake(料金表だけ)
# 3. 同時に: ジョブで過去の期間を作って受け口と Kafka に届ける / 台帳を landing/ に置いて docintake(台帳だけ、並列)
# 4. ジョブ: 苦情、正解、OCS の初期状態を作って置く
# 5. 受ける側: docintake(苦情。台帳の氏名を使うので台帳の後)、OCS の代役を新しい初期状態で起こし直す
# 6. 送り手(Container Apps)を、過去の終わりから起こす
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
TAG=${1:?"使い方: $0 <イメージのタグ>"}
ACA="$HERE/sender-aca.sh"
PEAK_RATE=${PEAK_RATE:-50}
SUBSCRIBERS=${SUBSCRIBERS:-0}
REPLICAS=${REPLICAS:-1}
FILE_RECORDS=${FILE_RECORDS:-200}
MAX_BACKLOG=${MAX_BACKLOG:-2000}
RIP=10.0.0.4   # 受ける側のプライベート IP
SFTP="sftp://opsim@$RIP:2222"
KEYS="--inbox-key /secrets/sftp-key --known-hosts /secrets/known_hosts"
GEN="python -m opsim.generate --seed 7 --out /data --landing /data/landing --raw /app/data/raw --derived /app/data/derived"
say() { echo "$(date -u +%H:%M:%S) $*"; }

on_vm() { AS_USER=vmuser RUN_TIMEOUT=${RUN_TIMEOUT:-14400} "$HERE/run.sh"; }

job() {   # Container Apps のジョブを1回走らせて、終わるまで待つ
  local name
  name=$(SENDER_CPU=4.0 SENDER_MEMORY=8Gi "$ACA" job "$TAG" sh -c "$1" | sed -n 's/^走らせた: //p')
  [ -n "$name" ] || { echo "ジョブを走らせられない" >&2; exit 1; }
  if ! "$ACA" job-wait "$name"; then
    "$ACA" logs job "$name" 60 || true
    exit 1
  fi
}

say "1. 同時に: 受ける側を空にして起こす / 模擬データの元(送り手の設定・台帳・参照表・タリフの文書)を作る"
"$ACA" down
( job "rm -rf /state/* && $GEN --phase prepare --peak-rate $PEAK_RATE --subscribers $SUBSCRIBERS --replicas $REPLICAS --file-records $FILE_RECORDS \
    && rm -rf /data/ledger && mkdir -p /data/ledger && mv /data/landing/subscribers.csv /data/ledger/" ) &
PREPARE=$!
on_vm <<'SH'
set -euo pipefail
cd ~/capstone-v2
export PUBLIC_HOST=app.example.com   # vm-deploy.sh と同じ
C="docker compose -f deploy/compose.yaml"
$C --profile jobs --profile sender --profile public down --remove-orphans >/dev/null 2>&1
P=$($C config --format json | python3 -c 'import json,sys; print(json.load(sys.stdin)["name"])')
for v in kafka pg vault_pg clickhouse keeper qdrant ckpt_intake ckpt_checks ocs; do docker volume rm -f "${P}_$v" >/dev/null; done
# コンテナ(root)が書いた物があるので、コンテナの中で消す。SFTP の鍵(data/runtime/sftp)は残す
$C run --rm --no-deps -v "$PWD/data:/data" --entrypoint sh ocs -c \
  'find /data/runtime -mindepth 1 -maxdepth 1 ! -name sftp -exec rm -rf {} +; rm -rf /data/generated/* /data/landing/*'
# 付ける場所は先に vmuser で作る(無いと Docker が root で作り、SFTP の受け口から書けない)
mkdir -p data/runtime/inbox data/runtime/rejected data/generated data/landing/ref
$C --profile public --profile sender up -d >/dev/null 2>&1
$C ps --format '{{.Service}}\t{{.Status}}' | sort
SH
wait $PREPARE

say "2. 参照表とタリフの文書を置き、seed と docintake(料金表だけ)"
job "opsim-engine upload --from /data/landing --to $SFTP/landing $KEYS"
on_vm <<'SH'
set -euo pipefail
cd ~/capstone-v2
C="docker compose -f deploy/compose.yaml"
$C --profile jobs run --rm seed > ~/rebuild-seed.log 2>&1
$C --profile jobs run --rm -e DOCINTAKE_PARTS=tariffs docintake > ~/rebuild-docintake.log 2>&1
tail -1 ~/rebuild-docintake.log
SH

say "3. 同時に: 過去の期間を作って届ける(山で毎秒 $PEAK_RATE 件) / 台帳を置いて取り込む(裏で)"
( job "opsim-engine upload --from /data/ledger --to $SFTP/landing $KEYS"
  on_vm <<'SH'
set -euo pipefail
cd ~/capstone-v2
docker compose -f deploy/compose.yaml --profile jobs run --rm -e DOCINTAKE_PARTS=subscribers docintake > ~/rebuild-ledger.log 2>&1
tail -1 ~/rebuild-ledger.log
SH
) &
LEDGER=$!
job "python -m opsim.generate --phase history --out /data --inbox $SFTP/inbox --kafka $RIP:29092 --max-backlog $MAX_BACKLOG $KEYS"
say "過去の期間を届け終えた。台帳の取り込みの終わりを待つ"
wait $LEDGER

say "4. 苦情、正解、OCS の初期状態を作って置く"
job "$GEN --phase finish && mkdir -p /tmp/g && cd /data \
  && cp ground_truth.json manifest.json ocs_seed.json ocs_subscribers.csv tariffs.json seeded_sensitive.json /tmp/g/ \
  && opsim-engine upload --from /tmp/g --to $SFTP/generated $KEYS \
  && opsim-engine upload --from /data/landing/complaints --to $SFTP/landing/complaints $KEYS"

say "5. 受ける側: docintake(苦情)と、OCS の代役を起こし直す"
on_vm <<'SH'
set -euo pipefail
cd ~/capstone-v2
C="docker compose -f deploy/compose.yaml"
$C --profile jobs run --rm -e DOCINTAKE_PARTS=complaints docintake > ~/rebuild-docintake2.log 2>&1
P=$($C config --format json | python3 -c 'import json,sys; print(json.load(sys.stdin)["name"])')
$C rm -sf ocs >/dev/null 2>&1 && docker volume rm -f "${P}_ocs" >/dev/null && $C up -d ocs >/dev/null 2>&1
sleep 10
$C ps --format '{{.Service}}\t{{.Status}}' | grep -E '^(ocs|collector|sftp)'
python3 -c 'import json; m=json.load(open("data/generated/manifest.json")); print(m["counts"])'
SH

say "6. 送り手を、過去の終わりから起こす"
"$ACA" up "$TAG"
say "終わり。取り込みが追いつくまでは、置き場と画面は途中の状態"
