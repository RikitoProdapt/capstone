#!/usr/bin/env bash
# VM の中身を空にして、過去の14日から流し直す。VM の上で vmuser として、裏で流す(1時間以上かかる)。
#
#   setsid nohup bash deploy/azure/vm-rebuild-data.sh > ~/rebuild.log 2>&1 < /dev/null &
#
# **置き場・Kafka・PostgreSQL のデータを消す。本人の許可を得てから流す(CLAUDE.md)。**
#
# 1. compose の部品を全部止め、データの volume を消す(Kafka、PostgreSQL、vault の PostgreSQL、ClickHouse、keeper、
#    Qdrant、Flink のチェックポイント、OCS)。data/runtime(送り手の状態、inbox、collector の控え、SFTP の鍵)も消す。
#    鍵(.secrets)、公開データ(data/raw、data/derived)、HTTPS の証明書(volume caddy)は残す。
#    送り手を別の VM に置いていたら、その送り手は先に止めておく(sender-vm.sh stop)。作り直したあと connect し直す。
# 2. 過去の14日を作り直す(opsim.generate。送り手と同じ仕組み・同じ量。PEAK_RATE(既定 50)、加入者の総数
#    SUBSCRIBERS(既定 型の人数)、装置の台数 REPLICAS(既定 1。送り手のプロセスの数はこれを割り切る)、
#    1ファイルの記録の上限 FILE_RECORDS(既定 200))。
# 3. 部品を起こし、seed → docintake → emit(EMIT_SPEED、既定 600 = 1秒で10分ぶん)の順に流す。
# 4. collector が inbox を拾い終えたら、送り手(live)を起こす。送り手は過去の14日の終わりから「いま」まで埋めて続ける。
set -euo pipefail
cd ~/capstone-v2
C="docker compose -f deploy/compose.yaml"
export PUBLIC_HOST=app.example.com   # vm-deploy.sh と同じ
DATA_VOLUMES="kafka pg vault_pg clickhouse keeper qdrant ckpt_intake ckpt_checks ocs"
PEAK_RATE=${PEAK_RATE:-50}
SUBSCRIBERS=${SUBSCRIBERS:-0}
REPLICAS=${REPLICAS:-1}
FILE_RECORDS=${FILE_RECORDS:-200}
EMIT_SPEED=${EMIT_SPEED:-600}
say() { echo "$(date -u +%H:%M:%S) $*"; }

say "1. 止めて、空にする"
$C --profile live --profile jobs --profile sender --profile public down --remove-orphans
P=$($C config --format json | python3 -c 'import json,sys; print(json.load(sys.stdin)["name"])')
for v in $DATA_VOLUMES; do docker volume rm -f "${P}_$v" >/dev/null; done
# data/runtime の中はコンテナ(root)が書いたものがあり、vmuser では消せない。コンテナの中で消す
$C --profile jobs run --rm --no-deps -v "$PWD/data:/data" emit sh -c 'rm -rf /data/runtime/*'
mkdir -p data/runtime/live data/runtime/inbox data/runtime/collected

say "2. 過去の14日を作る(山で毎秒 $PEAK_RATE 件)"
$C --profile jobs build emit
$C --profile jobs run --rm --no-deps -u "$(id -u):$(id -g)" -v "$PWD/data:/data" emit \
  python -m opsim.generate --seed 7 --out /data/generated --landing /data/landing --raw /data/raw --derived /data/derived \
  --peak-rate "$PEAK_RATE" --subscribers "$SUBSCRIBERS" --replicas "$REPLICAS" --file-records "$FILE_RECORDS" --quiet
python3 -c 'import json; m=json.load(open("data/generated/manifest.json")); print(m["counts"])'

say "3. 起こして、seed → docintake → emit"
$C --profile public up -d   # seed と docintake は、PostgreSQL と Kafka のトピックが用意できるのを待ってから動く(depends_on)
$C --profile jobs run --rm seed
$C --profile jobs run --rm docintake
$C --profile jobs run --rm emit python -m opsim.emit --bootstrap kafka:9092 --data /generated --inbox /inbox --speed "$EMIT_SPEED"

say "4. collector が inbox を拾い終えるのを待って、送り手を起こす"
while [ "$(find data/runtime/inbox -type f ! -name '.*' | wc -l)" -gt 0 ]; do sleep 30; done
$C --profile live up -d live
sleep 60
$C logs --no-log-prefix --tail 2 live
say "終わり。取り込みが追いつくまでは、置き場と画面は途中の状態"
