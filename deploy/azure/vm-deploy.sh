#!/usr/bin/env bash
# VM の上で動く側。deploy.sh が run.sh(Managed Run Command)で vmuser として流す。手で VM の上で流してもよい。
#
#   vm-deploy.sh <コミット> [compose のコンポーネント …(既定 全部)]
#
# - コードは GitHub から取る。VM の ~/.ssh/github_deploy は、このリポジトリを読むだけの deploy key。
#   取ってきた枝は ~/capstone-v2.git(bare)に置き、指定したコミットの中身だけを ~/capstone-v2 に出す。
# - ~/capstone-v2 は毎回作り直す(消したファイルが残らないように)。git に入らない物
#   (.secrets、data/generated、data/landing、data/runtime)は前の版から引き継ぐ。前の版は ~/capstone-v2.old に1つだけ残す。
# - デプロイしたコミットは ~/capstone-v2/DEPLOYED_COMMIT に書く。
# - ストア・Kafka・PostgreSQL のデータ(Docker の volume)は消さない。消すのは別の操作で、本人の許可が要る。
# - docker compose の出力は ~/deploy.log に残し、最後にコンポーネントの状態だけを出す(run-command が返す出力は短い)。
# - VM ごとに違うこと(公開する名前、起こす部品、コードの取り方など)は ~/capstone.env に書く。無ければ計測の VM
#   (example-vm、racopilot)の値で動く。画面の確かめ用の VM(example-ui-vm)の分は ui-env.sh create が書く。
#   CODE_URL(deploy.sh が渡す)があれば、コードは GitHub でなくその URL(git archive の tar.gz。ストレージの blob を VM の ID で読む)から取る。
set -euo pipefail

SHA=${1:?コミットを渡す}
shift
REPO=git@github.com:RikitoProdapt/capstone.git
export GIT_SSH_COMMAND="ssh -i $HOME/.ssh/github_deploy -o IdentitiesOnly=yes -o StrictHostKeyChecking=accept-new"

cd ~
# この VM の決まり
if [ -f ~/capstone.env ]; then . ~/capstone.env; fi
PUBLIC_HOST=${PUBLIC_HOST:-app.example.com}   # 画面を HTTPS で出す名前(公開 IP の DNS ラベル。README.md)
# API を呼んでよい別のオリジン。VM の画面は同じオリジンなので要らない。確認用の置き場(fe-preview.sh)は画面の確かめ用の VM を呼ぶ
CONSOLE_ORIGINS=${CONSOLE_ORIGINS:-http://localhost:8080}
SERVICES=${SERVICES:-}                         # 起こす部品(空なら全部)
ANALYTICS_RETENTION=${ANALYTICS_RETENTION:-on} # 古い記録を消す決まり。日付の決まったデータを置く VM は off
CODE_URL=${CODE_URL:-}

# 再デプロイは同時に1つだけ(run.sh は並べて流せるので、ほかのスレッドの再デプロイと場所の入れ替えがぶつからないように)
exec 9> ~/.deploy.lock
if ! flock -w 1800 9; then echo "ほかの再デプロイが30分たっても終わらない。あとでやり直す。" >&2; exit 1; fi
rm -f capstone-v2.tar.gz
if [ -n "$CODE_URL" ]; then
  # deploy key の無い VM。deploy.sh が置いた git archive を、この VM の ID(マネージド ID)で取り、中に書かれたコミットが合うか確かめる
  TOKEN=$(curl -sSf -H Metadata:true "http://169.254.169.254/metadata/identity/oauth2/token?api-version=2018-02-01&resource=https://storage.azure.com/" |
    python3 -c 'import json,sys; print(json.load(sys.stdin)["access_token"])')
  curl -sSf -H "Authorization: Bearer $TOKEN" -H 'x-ms-version: 2023-11-03' -o capstone-v2.tar.gz "$CODE_URL"
  if [ "$(gzip -dc capstone-v2.tar.gz | git get-tar-commit-id)" != "$SHA" ]; then
    echo "取ったコードが $SHA でない。何も変えていない。" >&2
    exit 1
  fi
else
  [ -d capstone-v2.git ] || git init -q --bare capstone-v2.git
  git --git-dir=capstone-v2.git fetch -q --prune "$REPO" '+refs/heads/*:refs/heads/*'
  if ! git --git-dir=capstone-v2.git cat-file -e "$SHA^{commit}" 2>/dev/null; then
    echo "GitHub に $SHA がない。push してから載せる。" >&2
    exit 1
  fi
fi

# 引き継ぐ物が移せるか先に確かめる(途中で止まると、移した物だけが新しい場所に残る)。
# コンテナが root で作った場所は、ここ(vmuser)からは移せない。
for p in .secrets data/generated data/landing data/runtime; do
  if [ -d "capstone-v2/$p" ] && [ ! -w "capstone-v2/$p" ]; then
    echo "capstone-v2/$p を移せない(持ち主が $(stat -c %U "capstone-v2/$p"))。root で chown -R vmuser: してから載せ直す。何も変えていない。" >&2
    exit 1
  fi
done

rm -rf capstone-v2.new
mkdir capstone-v2.new
if [ -n "$CODE_URL" ]; then tar -xzf capstone-v2.tar.gz -C capstone-v2.new && rm -f capstone-v2.tar.gz
else git --git-dir=capstone-v2.git archive "$SHA" | tar -x -C capstone-v2.new; fi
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
bash deploy/secrets.sh     # 足りない鍵だけを作る(ある鍵は作り直さない)。要る鍵が増えた時のため、毎回流す
export KEY_VAULT_URL=https://example-kv.vault.azure.net   # 外部のサービスの鍵のストア(README.md)
export PUBLIC_HOST CONSOLE_ORIGINS ANALYTICS_RETENTION
C="docker compose -f deploy/compose.yaml"
# Kafka の VNET の口と SFTP は、この VM のプライベート IP にだけ開く(deploy/compose.yaml)
echo "VNET_IP=$(ip -4 -o addr show eth0 | awk '{print $4}' | cut -d/ -f1)" > deploy/.env
# 置き場のオリジンは .env にも書く。compose は毎回 .env を読むので、vm-deploy.sh 以外(rebuild.sh、手で起こし直すなど)で
# 部品を作り直しても API が置き場からの呼び出しを断らない(2026-12-15 に、作り直しで消えて画面が Server unreachable になった)
echo "CONSOLE_ORIGINS=$CONSOLE_ORIGINS" >> deploy/.env
echo "ANALYTICS_RETENTION=$ANALYTICS_RETENTION" >> deploy/.env   # 同じ理由で、古い記録を消す決まりも
echo "GRAFANA_ROOT_URL=https://$PUBLIC_HOST/grafana/" >> deploy/.env   # 進み具合の画面(Grafana)の外からの名前
# 通信会社の側の操作ページ(Container Apps の環境 opsim-env の中。sender-aca.sh operator)。環境を作り直したら変わる
echo "CARRIER_UPSTREAM=${CARRIER_UPSTREAM:-10.0.2.75:80}" >> deploy/.env
echo "CARRIER_HOST=${CARRIER_HOST:-opsim-operator.example-env.exampleregion.azurecontainerapps.io}" >> deploy/.env
# コンテナが書く場所は、先に vmuser で作っておく(無いと Docker が root で作り、次にデプロイする時に移せない)
mkdir -p data/runtime/inbox data/runtime/rejected data/generated data/landing/ref
# 作るのは、1回流すコンポーネント(profile jobs: seed、docintake)のイメージも含めて全部(SERVICES があれば、その部品と seed)。
# 含めないと、それらだけ古いコードのまま残る。
# 送り手(通信会社の代わり)は Container Apps で動かす(deploy/azure/sender-aca.sh)。SFTP の鍵
# data/runtime/sftp/authorized_keys があれば、受け口の sftp を起こす。
# 部品を名前で渡さなければ、この VM の部品(SERVICES。空なら全部)。名前で起こすと、それが待つ部品(depends_on)も起きる
# 外からの入り口(caddy)と、進み具合の画面(profile observe: Grafana など)も起こす
BUILD=(${1:+"$@" migrate vault-migrate})
if [ $# -eq 0 ] && [ -n "$SERVICES" ]; then
  read -ra PARTS <<< "$SERVICES caddy"; set -- "${PARTS[@]}"
  BUILD=("$@" migrate vault-migrate seed)   # 1回流す seed(利用者)も、この VM で使うので新しいコードにそろえる
fi
UP=(--profile public --profile observe up -d)
if [ -e data/runtime/sftp/authorized_keys ]; then UP=(--profile public --profile observe --profile sender up -d); fi
# PostgreSQL の形は、compose の migrate と vault-migrate(Flyway)が、DB を使う部品より先に当てる(store/postgres/README.md)。
# 版はイメージに焼くので、コンポーネントを選んで載せるときも、migrate と vault-migrate は作り直す(選んだ部品が新しい版を要るとき)。
if ! { $C --profile jobs --profile public --profile observe build "${BUILD[@]}" && $C "${UP[@]}" "$@"; } > ~/deploy.log 2>&1; then
  tail -40 ~/deploy.log >&2
  exit 1
fi
$C ps --format '{{.Service}}\t{{.Status}}'
echo "載せた: $SHA"
