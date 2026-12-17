"""試作用の利用者と、役割ごとの上限の初期値を入れる。

    uv run python -m racopilot.auth.seed            # PG_DSN の先に入れる

パスワードはその場で作り、`.secrets/demo-users.json` に書く(git には入れない)。画面には出さない。
同じ場所に `demo-fixed-passwords.json`({"user_id": "パスワード"})があれば、そこに書いた利用者だけはその値にする
(作り直しても変わらないパスワードが要るとき。本人の判断で置く)。
"""
from __future__ import annotations

import json
import os
import secrets
import sys
from pathlib import Path

from racopilot import db
from racopilot.auth import service

# (user_id, 表示名, 役割, 権限, circle, 経路)
DEMO_USERS: tuple[tuple[str, str, tuple[str, ...], tuple[str, ...], str | None, str | None], ...] = (
    ("analyst1", "RA analyst 1", ("ra_analyst",), (), None, None),
    ("analyst2", "RA analyst 2", ("ra_analyst",), (), None, None),
    ("care07", "Care agent CIRCLE07", ("care_agent",), (), "CIRCLE07", None),
    ("care03", "Care agent CIRCLE03", ("care_agent",), (), "CIRCLE03", None),
    ("care07u", "Care lead CIRCLE07 (unmask)", ("care_agent",), ("unmask",), "CIRCLE07", None),
    ("partner1", "Partner agent", ("partner_agent",), (), None, "partner"),
    ("retail1", "Retail agent", ("retail_agent",), (), None, "retail"),
    ("fraud1", "Fraud investigator", ("fraud_investigator",), ("unmask",), None, None),
    ("ops1", "Approver (operations) 1", ("approver_ops",), (), None, None),
    ("ops2", "Approver (operations) 2", ("approver_ops",), (), None, None),
    ("fin1", "Approver (finance) 1", ("approver_finance",), (), None, None),
    # 取り消しは「依頼した本人を除く」同じ役割の承認が要る。finance が依頼したときに承認できる2人目
    ("fin2", "Approver (finance) 2", ("approver_finance",), (), None, None),
    ("secadmin", "Security admin", ("security_admin",), (), None, None),
    # デモで全部を見て回るための1人。読める範囲が最も広い役割(分析・不正の調査・監査)とマスクの解除を持つ。
    # 承認の役割は持たせない(提案した本人が承認まで通せる人を作らない)
    ("admin", "Admin (view all)", ("ra_analyst", "fraud_investigator", "security_admin"), ("unmask",), None, None),
)

# 役割ごとの上限の初期値。業務側が決める値で、ここは試作の仮置き。
# (役割, propose|approve, kind, scope, 1加入者あたりの上限, 合計の上限)。行が無い組み合わせはできない。
DEFAULT_LIMITS: tuple[tuple[str, str, str, str, float | None, float | None], ...] = (
    ("care_agent", "propose", "credit", "single", 500, 500),
    ("ra_analyst", "propose", "credit", "single", 2000, 2000),
    ("ra_analyst", "propose", "credit", "bulk", 5000, 10_000_000),
    ("ra_analyst", "propose", "tariff_rollback", "bulk", None, None),
    ("ra_analyst", "propose", "settlement_hold", "single", None, None),
    ("fraud_investigator", "propose", "credit", "single", 2000, 2000),
    ("fraud_investigator", "propose", "credit", "bulk", 5000, 10_000_000),
    ("fraud_investigator", "propose", "settlement_hold", "single", None, None),
    ("approver_ops", "approve", "credit", "single", 2000, 2000),
    ("approver_ops", "approve", "credit", "bulk", 5000, 5_000_000),
    ("approver_ops", "approve", "tariff_rollback", "bulk", None, None),
    ("approver_ops", "approve", "settlement_hold", "single", None, None),
    ("approver_finance", "approve", "credit", "single", 5000, 5000),
    ("approver_finance", "approve", "credit", "bulk", 5000, 10_000_000),
    ("approver_finance", "approve", "tariff_rollback", "bulk", None, None),
)


def seed_limits(conn) -> None:
    """上限の初期値。既にある行は変えない(業務側が変えた値を消さない)。"""
    for row in DEFAULT_LIMITS:
        conn.execute(
            """INSERT INTO approval_limit (role, action, kind, scope, max_per_subscriber, max_total)
               VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""", row)


def seed_users(conn, secrets_path: str | Path) -> dict[str, str]:
    """利用者を作り、パスワードをファイルに書く。返り値は user_id -> パスワード(呼んだ側は表示しないこと)。"""
    path = Path(secrets_path)
    fixed_file = path.with_name("demo-fixed-passwords.json")
    fixed: dict[str, str] = json.loads(fixed_file.read_text(encoding="utf-8")) if fixed_file.exists() else {}
    passwords: dict[str, str] = {}
    for user_id, name, roles, ents, circle, channel in DEMO_USERS:
        passwords[user_id] = fixed.get(user_id) or secrets.token_urlsafe(18)
        service.create_user(conn, user_id, name, passwords[user_id], list(roles), list(ents), circle, channel)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"users": [
        {"user_id": u, "password": passwords[u], "roles": list(r), "entitlements": list(e),
         "circle": c, "channel": ch} for u, _, r, e, c, ch in DEMO_USERS]}, indent=2), encoding="utf-8")
    try:
        os.chmod(path, 0o600)
        # compose では root で動かす(.secrets は持ち主しか入れないため)。そのままだとファイルの持ち主が root になり、
        # 機械の利用者がデモの前に読めない。置き場所のディレクトリの持ち主に渡す
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            owner = path.parent.stat()
            os.chown(path, owner.st_uid, owner.st_gid)
    except OSError:
        pass
    return passwords


def main() -> int:
    from racopilot.config import Settings

    dsn = Settings.from_env().pg_dsn     # PG_DSN、無ければ PG_HOST + PG_PASSWORD_FILE
    if not dsn:
        print("PG_DSN も PG_HOST も設定されていない", file=sys.stderr)
        return 2
    out = Path(os.environ.get("DEMO_USERS_FILE", db.REPO_ROOT / ".secrets" / "demo-users.json"))
    with db.transaction(dsn) as conn:
        seed_limits(conn)
        seed_users(conn, out)
    print(f"利用者 {len(DEMO_USERS)} 人と上限の初期値を入れた。パスワードは {out} に書いた(表示しない)。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
