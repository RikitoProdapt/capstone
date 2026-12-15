#!/usr/bin/env bash
# 受ける側の VM で、ステップごとの速さ(毎秒何件)を測る。VM の上で vmuser として流す:
#
#   AS_USER=vmuser deploy/azure/run.sh deploy/azure/vm-rates.sh          # 既定は 120 秒の間で測る
#   (VM の上で直に)SECONDS_TO_MEASURE=300 ~/capstone-v2/deploy/azure/vm-rates.sh
#
# 測るもの(同じ間の前後の差を秒で割る):
# - Kafka の列に入る速さ: 各トピックの末尾の位置の進み。
# - 係が読む速さ: 取り込み(ra-intake)・検査(ra-checks)・ストアに入れる係(racopilot-loader)が読み終えた位置の進み。
#   まだ読んでいない量(遅れ)も出す。遅れがあるときの読む速さは、その係が出せる上限に近い。
# - ClickHouse に入る速さ: 表ごとの行の数の増え(畳む前の行。同じ ID の出し直しも数える)。
# - 各コンテナの CPU(コア数。1.00 = 1コアを使い切り)。
# 流しても何も変えない(読むだけ)。
set -euo pipefail
cd ~/capstone-v2/deploy
T=${SECONDS_TO_MEASURE:-120}
K="docker compose exec -T kafka /opt/kafka/bin"

ends() {   # トピック 末尾の位置(区画の合計)
  $K/kafka-get-offsets.sh --bootstrap-server localhost:9092 --time -1 2>/dev/null |
    awk -F: '{s[$1]+=$3} END {for (t in s) print t, s[t]}'
}
groups() {   # 係 トピック 読み終えた位置 遅れ
  for g in ra-intake ra-checks racopilot-loader; do
    $K/kafka-consumer-groups.sh --bootstrap-server localhost:9092 --describe --group $g 2>/dev/null |
      awk -v g=$g 'NR>1 && $4 ~ /^[0-9]+$/ {c[$2]+=$4; l[$2]+=$6} END {for (t in c) print g, t, c[t], l[t]}'
  done
}
rows() {
  docker compose exec -T clickhouse clickhouse-client -q \
    "SELECT table, sum(rows) FROM system.parts WHERE active AND database = 'ra' GROUP BY table FORMAT TSV"
}

A=$(mktemp -d)
ends > $A/e0; groups > $A/g0; rows > $A/r0
sleep "$T"
ends > $A/e1; groups > $A/g1; rows > $A/r1
docker stats --no-stream --format '{{.Name}} {{.CPUPerc}}' > $A/cpu

python3 - "$A" "$T" <<'PY'
import sys, os
d, t = sys.argv[1], float(sys.argv[2])
def load(name, key_n):
    out = {}
    for line in open(os.path.join(d, name)):
        f = line.split()
        if len(f) > key_n:
            out[tuple(f[:key_n])] = [float(x) for x in f[key_n:]]
    return out
e0, e1 = load("e0", 1), load("e1", 1)
print(f"測った間: {t:.0f} 秒")
print("\n# Kafka の列に入る速さ(件/秒)")
for k in sorted(e1):
    r = (e1[k][0] - e0.get(k, [e1[k][0]])[0]) / t
    if not k[0].startswith("__"):
        print(f"{k[0]:16s} {r:10.0f}")
g0, g1 = load("g0", 2), load("g1", 2)
print("\n# 係が読む速さ(件/秒)と、まだ読んでいない量(件)")
for k in sorted(g1):
    r = (g1[k][0] - g0.get(k, [g1[k][0]])[0]) / t
    print(f"{k[0]:18s} {k[1]:16s} {r:10.0f} {g1[k][1]:14.0f}")
r0, r1 = load("r0", 1), load("r1", 1)
print("\n# ClickHouse に入る速さ(行/秒)")
for k in sorted(r1):
    print(f"{k[0]:16s} {(r1[k][0] - r0.get(k, [0])[0]) / t:10.0f}")
print("\n# CPU(コア)")
for line in open(os.path.join(d, "cpu")):
    n, c = line.split()
    print(f"{n.replace('racopilot-', ''):28s} {float(c.rstrip('%')) / 100:5.2f}")
PY
rm -rf "$A"
