#!/usr/bin/env bash
# 開発用のコンテナで、Docker のデーモンを、止まっていれば起こす(記録は /var/log/dockerd.log)。何度流しても同じ。
# dev/up.sh(作業の初め)と dev/setup.sh(コンテナを作るとき)が使う。
set -euo pipefail
docker info >/dev/null 2>&1 && exit 0
printf '[dockerd] Docker のデーモンを起こす\n' >&2
# コンテナを止めて再開すると、前の containerd の番号(PID)のファイルが残る。その番号を別のプロセスが使っていると、
# dockerd は containerd が動いていると思って待ち、起きられない。中身が containerd でなければ消す
pidf=/var/run/docker/containerd/containerd.pid
if [ -f "$pidf" ] && [ "$(cat "/proc/$(cat "$pidf")/comm" 2>/dev/null)" != containerd ]; then rm -f "$pidf"; fi
setsid nohup dockerd >/var/log/dockerd.log 2>&1 < /dev/null &
for _ in $(seq 60); do docker info >/dev/null 2>&1 && exit 0; sleep 0.5; done
printf '[dockerd] Docker が起きない(/var/log/dockerd.log)\n' >&2
exit 1
