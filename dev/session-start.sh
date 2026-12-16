#!/usr/bin/env bash
# SessionStart のフック(.claude/settings.json)。クラウドのコンテナでだけ、TEST_POSTGRES_URL と TEST_CLICKHOUSE_URL を
# セッションの環境変数にし、dev/up.sh(Docker、テスト用の PostgreSQL・ClickHouse)を裏で流す。手元の機械では何もしない。
# 起き終わるのは待たない(イメージの取得と health の待ちで、DB の要らない用事まで最初の返答が遅れるため)。
# DB を使う試験の前に dev/up.sh を流せば、裏の起動が終わるまで待ってから返る。
[ "${CLAUDE_CODE_REMOTE:-}" = "true" ] || exit 0
cd "$(dirname "${BASH_SOURCE[0]}")/.."
log=/var/log/capstone-dev-up.log
if exports="$(dev/up.sh --env 2>"$log")"; then
  [ -n "${CLAUDE_ENV_FILE:-}" ] && printf '%s\n' "$exports" >> "$CLAUDE_ENV_FILE"
fi
setsid nohup dev/up.sh >/dev/null 2>>"$log" </dev/null &
echo "dev/up.sh を裏で流している(記録は $log)。DB を使う試験の前に dev/up.sh を流すと、起き終わるまで待つ"
exit 0
