#!/usr/bin/env bash
# deploy/compose.yaml のイメージを、開発用のコンテナでそろえる。取るものは取り、作るものは VM と同じ Dockerfile のまま作る。
# コンテナを作るときに dev/setup.sh が流すので、ふだんはコードを変えたサービスを作り直すときに使う。
#   dev/images.sh                      # 全部
#   dev/images.sh collector intake-jobmanager checks-jobmanager
#
# クラウドのコンテナでは、外への HTTPS を中継が受け直す(/root/.ccr/ca-bundle.crt の証明書で)。ビルドの中の道具(uv、
# npm、Maven、cargo)はこの証明書を知らないので、取りに行くところで落ちる。そこで、Dockerfile の FROM にある元の
# イメージを、同じ名前のまま「中継の証明書を信用するもの」に置き換えてからビルドする(Docker は手元にある名前を先に使う)。
# 置き換えはこのコンテナの Docker の中だけで、VM のイメージと Dockerfile は変わらない。中継が無い所では何もせずにビルドする。
# 置き換えた元のイメージには印(ラベル ccr.ca。束と置き換え方から作る)を付け、印が同じなら置き換えない。
# docker pull で元に戻ったら、もう一度流せば置き換え直す。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BUNDLE=/root/.ccr/ca-bundle.crt
log() { printf '[images] %s\n' "$*" >&2; }

# 道具ごとの読み先を、ぜんぶ同じ束に向ける。Java は自分の信用の倉庫(cacerts)しか見ないので、束を PKCS12 にして足す
WRAP='ARG BASE
FROM ${BASE}
COPY ca-bundle.crt cacerts.p12 /etc/ccr/
USER root
RUN if command -v keytool >/dev/null; then keytool -importkeystore -noprompt -srckeystore /etc/ccr/cacerts.p12 -srcstorepass changeit -cacerts -deststorepass changeit >/dev/null; fi
ENV SSL_CERT_FILE=/etc/ccr/ca-bundle.crt REQUESTS_CA_BUNDLE=/etc/ccr/ca-bundle.crt CURL_CA_BUNDLE=/etc/ccr/ca-bundle.crt \
    NODE_EXTRA_CA_CERTS=/etc/ccr/ca-bundle.crt CARGO_HTTP_CAINFO=/etc/ccr/ca-bundle.crt UV_SYSTEM_CERTS=1 PIP_CERT=/etc/ccr/ca-bundle.crt'

if [ -f "$BUNDLE" ]; then
  mark=$( { echo "$WRAP"; cat "$BUNDLE"; } | sha256sum | cut -c1-12)
  ctx=""
  for base in $(sed -n 's/^FROM \([^ ]*\).*/\1/p' "$ROOT"/deploy/docker/*.Dockerfile | sort -u); do
    now=$(docker image inspect -f '{{index .Config.Labels "ccr.ca"}}' "$base" 2>/dev/null || echo none)
    [ "$now" = "$mark" ] && continue
    if [ -z "$ctx" ]; then
      ctx=$(mktemp -d)
      trap 'rm -rf "$ctx"' EXIT
      echo "$WRAP" > "$ctx/Dockerfile"
      cp "$BUNDLE" "$ctx/ca-bundle.crt"
      # コンテナからの通信を受け直す証明書は、手元の通信のものと別なので、束を丸ごと入れる
      # (keytool は1回に1枚しか入れられないので、1分ほどかかる。置き換えるものがあるときだけ作る)
      awk -v d="$ctx" '/BEGIN CERT/{n++} {print > sprintf("%s/c%03d.pem", d, n)}' "$BUNDLE"
      for f in "$ctx"/c*.pem; do
        keytool -importcert -noprompt -storetype PKCS12 -keystore "$ctx/cacerts.p12" -storepass changeit \
          -alias "ccr-$(basename "$f" .pem)" -file "$f" >/dev/null
      done
    fi
    # 手元に無いか、前の印で置き換えたものなら、元のイメージを取り直す
    if [ "$now" != "<no value>" ] && [ "$now" != "" ]; then log "取る: $base"; docker pull -q "$base" >/dev/null; fi
    user=$(docker image inspect -f '{{.Config.User}}' "$base")
    log "中継の証明書を足す: $base"
    docker build -q --label ccr.ca="$mark" --build-arg BASE="$base" -t "$base" "$ctx" >/dev/null
    # 元のイメージの利用者に戻す(USER root のままだと、元が root 以外のイメージの振る舞いが変わる)
    if [ -n "$user" ] && [ "$user" != root ] && [ "$user" != 0 ]; then
      printf 'FROM %s\nUSER %s\n' "$base" "$user" | docker build -q --label ccr.ca="$mark" -t "$base" - >/dev/null
    fi
  done
fi

bash "$ROOT/deploy/secrets.sh" >/dev/null   # compose が読む .secrets/(無いものだけ作る)
C=(docker compose -f "$ROOT/deploy/compose.yaml" --profile jobs --profile sender --profile public)
[ $# -gt 0 ] || "${C[@]}" pull -q --ignore-buildable
"${C[@]}" build "$@"
