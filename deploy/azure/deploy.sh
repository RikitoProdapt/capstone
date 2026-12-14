#!/usr/bin/env bash
# Azure の VM に、コミット済みのものを載せて作り直す。手で打つ(自動では動かさない)。
#
#   deploy/azure/deploy.sh [コミット(既定 HEAD)] [compose の部品 …(既定 全部)]
#
# - 載せるのは GitHub に push 済みのコミットだけ。VM が deploy key で GitHub から取る(作業途中のファイルは載らない)。
# - VM への指示は az vm run-command で送る(SSH は使わない)。
#   az にログインしていなければ、サービスプリンシパル(この VM に run-command を送ることだけを許した Azure の
#   アカウント)で入る。AZURE_CLIENT_ID、AZURE_TENANT_ID、AZURE_CLIENT_SECRET を環境に置く(クラウドの環境の設定。
#   秘密は本人が入れる)。作り方は deploy/azure/README.md。
# - VM の上でしていること(作り直し、引き継ぐ物、DEPLOYED_COMMIT、データを消さないこと)は vm-deploy.sh に書いた。
#   流すのは、載せるコミットの中の vm-deploy.sh。
# 宛先は AZ_RG(既定 example-rg)と AZ_VM(既定 example-vm)で変えられる。
set -euo pipefail

REF=${1:-HEAD}
[ $# -gt 0 ] && shift
RG=${AZ_RG:-example-rg}
NAME=${AZ_VM:-example-vm}

if ! az account show >/dev/null 2>&1; then
  : "${AZURE_CLIENT_ID:?az にログインしていない。AZURE_CLIENT_ID などを環境に置く(deploy/azure/README.md)}"
  az login --service-principal -u "$AZURE_CLIENT_ID" -p "$AZURE_CLIENT_SECRET" --tenant "$AZURE_TENANT_ID" -o none
fi

cd "$(git rev-parse --show-toplevel)"
SHA=$(git rev-parse --verify "$REF^{commit}")
echo "載せる: $SHA  $(git log -1 --format=%s "$SHA")"

SCRIPT=$(mktemp)
trap 'rm -f "$SCRIPT"' EXIT
{
  printf 'sudo -u vmuser -H bash -s -- %q' "$SHA"
  for a in "$@"; do printf ' %q' "$a"; done
  printf " <<'VM_DEPLOY'\n"
  git show "$SHA:deploy/azure/vm-deploy.sh"
  printf 'VM_DEPLOY\n'
} > "$SCRIPT"

OUT=$(az vm run-command invoke -g "$RG" -n "$NAME" --command-id RunShellScript \
  --scripts @"$SCRIPT" --query 'value[0].message' -o tsv)
echo "$OUT"
grep -q "^載せた: $SHA" <<< "$OUT"
