#!/usr/bin/env bash
# Azure の VM に、コミット済みのものを載せて作り直す。手で打つ(自動では動かさない)。
#
#   deploy/azure/deploy.sh [コミット(既定 HEAD)] [compose の部品 …(既定 全部)]
#
# - 載せるのは GitHub に push 済みのコミットだけ。VM が deploy key で GitHub から取る(作業途中のファイルは載らない)。
# - VM への指示は run.sh(Azure の Managed Run Command)で送る(README.md)。ほかのスレッドの載せ直しと重なったら、
#   VM の上で鍵を取って順番に流す(vm-deploy.sh)。
# - VM の上でしていること(作り直し、引き継ぐ物、DEPLOYED_COMMIT、データを消さないこと)は vm-deploy.sh に書いた。
#   流すのは、載せるコミットの中の vm-deploy.sh。
# 宛先は AZ_RG(既定 example-rg)と AZ_VM(既定 example-vm)で変えられる(run.sh)。
set -euo pipefail

REF=${1:-HEAD}
[ $# -gt 0 ] && shift
cd "$(git rev-parse --show-toplevel)"
SHA=$(git rev-parse --verify "$REF^{commit}")
echo "載せる: $SHA  $(git log -1 --format=%s "$SHA")"

# 載せるコミットの中の vm-deploy.sh の頭に、引数を置く1行(set --)を足して、vmuser として流す
OUT=$( { printf 'set --'; printf ' %q' "$SHA" "$@"; printf '\n'; git show "$SHA:deploy/azure/vm-deploy.sh"; } |
  AS_USER=vmuser deploy/azure/run.sh)
echo "$OUT"
grep -q "^載せた: $SHA" <<< "$OUT"
