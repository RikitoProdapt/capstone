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
set -euo pipefail

SHA=${1:?コミットを渡す}
shift
REPO=git@github.com:RikitoProdapt/capstone.git
export GIT_SSH_COMMAND="ssh -i $HOME/.ssh/github_deploy -o IdentitiesOnly=yes -o StrictHostKeyChecking=accept-new"

cd ~
# 再デプロイは同時に1つだけ(run.sh は並べて流せるので、ほかのスレッドの再デプロイと場所の入れ替えがぶつからないように)
exec 9> ~/.deploy.lock
if ! flock -w 1800 9; then echo "ほかの再デプロイが30分たっても終わらない。あとでやり直す。" >&2; exit 1; fi
[ -d capstone-v2.git ] || git init -q --bare capstone-v2.git
git --git-dir=capstone-v2.git fetch -q --prune "$REPO" '+refs/heads/*:refs/heads/*'
if ! git --git-dir=capstone-v2.git cat-file -e "$SHA^{commit}" 2>/dev/null; then
  echo "GitHub に $SHA がない。push してから載せる。" >&2
  exit 1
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
git --git-dir=capstone-v2.git archive "$SHA" | tar -x -C capstone-v2.new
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
export PUBLIC_HOST=app.example.com     # 画面を HTTPS で出す名前(公開 IP の DNS ラベル。README.md)
# API を呼んでよい別のオリジン: 画面の確認用の置き場(fe-preview.sh)。VM の画面は同じオリジンなので要らない
export CONSOLE_ORIGINS=http://localhost:8080,https://examplefrontend.z00.web.core.windows.net
C="docker compose -f deploy/compose.yaml"
# Kafka の VNET の口と SFTP は、この VM のプライベート IP にだけ開く(deploy/compose.yaml)
echo "VNET_IP=$(ip -4 -o addr show eth0 | awk '{print $4}' | cut -d/ -f1)" > deploy/.env
# 置き場のオリジンは .env にも書く。compose は毎回 .env を読むので、vm-deploy.sh 以外(rebuild.sh、手で起こし直すなど)で
# 部品を作り直しても API が置き場からの呼び出しを断らない(2026-12-15 に、作り直しで消えて画面が Server unreachable になった)
echo "CONSOLE_ORIGINS=$CONSOLE_ORIGINS" >> deploy/.env
echo "GRAFANA_ROOT_URL=https://$PUBLIC_HOST/grafana/" >> deploy/.env
# コンテナが書く場所は、先に vmuser で作っておく(無いと Docker が root で作り、次にデプロイする時に移せない)
mkdir -p data/runtime/inbox data/runtime/rejected data/generated data/landing/ref
# 作るのは、1回流すコンポーネント(profile jobs: seed、docintake)のイメージも含めて全部。
# 含めないと、それらだけ古いコードのまま残る。
# 送り手(通信会社の代わり)は Container Apps で動かす(deploy/azure/sender-aca.sh)。SFTP の鍵
# data/runtime/sftp/authorized_keys があれば、受け口の sftp を起こす。
UP=(--profile public --profile observe up -d)   # 外からの入り口(caddy)と、進み具合の画面(Grafana)も起こす
if [ -e data/runtime/sftp/authorized_keys ]; then UP=(--profile public --profile observe --profile sender up -d); fi
# PostgreSQL の形は、ボリュームを最初に作ったときにしか当たらない(initdb)。足した列や表を既存の DB にも当てるため、
# 部品を起こす前に毎回流す。schema.sql は IF NOT EXISTS で書いてあり、何度流してもデータを消さない(racopilot.db)。
# (2026-12-15 に、新しい API が無い列 assigned_to を読み、一覧が 500 になった)
# コンテナの中の 10-schema.sql は、コンテナを作ったときのフォルダ(入れ替える前のリポジトリ)を指すので古い。
# いまのリポジトリのファイルを標準入力で流す。
SCHEMA=(exec -T postgres sh -c 'psql -v ON_ERROR_STOP=1 -q -U "$POSTGRES_USER" -d "$POSTGRES_DB" -f -')
if ! { $C --profile jobs build "$@" && $C up -d --wait postgres && $C "${SCHEMA[@]}" < store/postgres/schema.sql && $C "${UP[@]}" "$@"; } > ~/deploy.log 2>&1; then
  tail -40 ~/deploy.log >&2
  exit 1
fi
$C ps --format '{{.Service}}\t{{.Status}}'
echo "載せた: $SHA"
