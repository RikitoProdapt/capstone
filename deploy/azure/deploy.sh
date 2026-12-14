#!/usr/bin/env bash
# Azure の VM に、コミット済みのものを載せて作り直す。手で打つ(自動では動かさない)。
#
#   deploy/azure/deploy.sh [コミット(既定 HEAD)] [compose の部品 …(既定 全部)]
#
# - 作業途中のファイルは載らない(git archive で、指定したコミットの中身だけを送る)。
# - VM の ~/capstone-v2 は毎回作り直す(消したファイルが VM に残らないように)。git に入らない物
#   (.secrets、data/generated、data/landing、data/runtime)は前の版から引き継ぐ。前の版は ~/capstone-v2.old に1つだけ残す。
# - 載せたコミットは VM の ~/capstone-v2/DEPLOYED_COMMIT に書く。
# - 置き場・Kafka・PostgreSQL のデータ(Docker の volume)は消さない。消すのは別の操作で、本人の許可が要る。
# 接続先は VM_HOST(既定 vmuser@vm.example.com)と VM_KEY(既定 ~/.ssh/capstone_azure)で変えられる。
set -euo pipefail

REF=${1:-HEAD}
[ $# -gt 0 ] && shift
VM=${VM_HOST:-vmuser@vm.example.com}
KEY=${VM_KEY:-$HOME/.ssh/capstone_azure}

cd "$(git rev-parse --show-toplevel)"
SHA=$(git rev-parse --verify "$REF^{commit}")
echo "載せる: $SHA  $(git log -1 --format=%s "$SHA")"

ssh_vm() { ssh -i "$KEY" -o BatchMode=yes "$VM" "$@"; }

git archive "$SHA" | ssh_vm 'set -e; rm -rf ~/capstone-v2.new; mkdir ~/capstone-v2.new; tar -x -C ~/capstone-v2.new'

ssh_vm bash -s -- "$SHA" "$@" <<'REMOTE'
set -euo pipefail
SHA=$1; shift
cd ~
for p in .secrets data/generated data/landing data/runtime; do
  if [ -e "capstone-v2/$p" ]; then
    mkdir -p "capstone-v2.new/$(dirname "$p")"
    mv "capstone-v2/$p" "capstone-v2.new/$p"
  fi
done
rm -rf capstone-v2.old
if [ -d capstone-v2 ]; then mv capstone-v2 capstone-v2.old; fi
mv capstone-v2.new capstone-v2
echo "$SHA" > capstone-v2/DEPLOYED_COMMIT

cd capstone-v2
[ -s .secrets/jwt.key ] || bash deploy/secrets.sh
C="docker compose -f deploy/compose.yaml"
$C build "$@"
$C up -d "$@"
$C ps --format '{{.Service}}\t{{.Status}}'
REMOTE
echo "載せた: $SHA"
