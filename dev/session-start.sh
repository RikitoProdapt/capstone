#!/usr/bin/env bash
# SessionStart のフック(.claude/settings.json)。クラウドのコンテナでだけ dev/up.sh を流し、
# TEST_POSTGRES_URL と TEST_CLICKHOUSE_URL をセッションの環境変数にする。手元の機械では何もしない。
# 起こせなくてもセッションは止めない(何が起きたかを出して、テストは飛ばされる)。
[ "${CLAUDE_CODE_REMOTE:-}" = "true" ] || exit 0
cd "$(dirname "${BASH_SOURCE[0]}")/.."
if exports="$(dev/up.sh 2>/var/log/capstone-dev-up.log)"; then
  [ -n "${CLAUDE_ENV_FILE:-}" ] && printf '%s\n' "$exports" >> "$CLAUDE_ENV_FILE"
  echo "dev/up.sh: Docker、テスト用の PostgreSQL・ClickHouse は動いている(TEST_POSTGRES_URL、TEST_CLICKHOUSE_URL を設定した)"
else
  echo "dev/up.sh が失敗した(記録は /var/log/capstone-dev-up.log)。手で eval \"\$(dev/up.sh)\" を流して直すこと"
fi
exit 0
