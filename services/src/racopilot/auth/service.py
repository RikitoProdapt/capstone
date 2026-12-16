"""ログイン、セッション、利用者の読み直し。試作の代用 IdP。"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

from racopilot import audit
from racopilot.auth.policy import Denied, ROLES, Principal

SESSION_HOURS = 8
_ALG = "HS256"
_hasher = PasswordHasher()
# 利用者がいないときも同じだけ時間を使うための、使い捨てのハッシュ(起動のたびに作る)
_DUMMY_HASH = _hasher.hash(uuid.uuid4().hex)


class AuthError(Exception):
    """認証できない。理由は監査記録用で、外には返さない。"""

    def __init__(self, reason: str, user_id: str | None = None):
        super().__init__(reason)
        self.reason = reason
        self.user_id = user_id


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def _load_principal(conn, user_id: str, session_id: str | None) -> Principal | None:
    user = conn.execute("SELECT user_id, display_name, circle, channel, active FROM app_user WHERE user_id=%s",
                        (user_id,)).fetchone()
    if not user or not user["active"]:
        return None
    roles = [r["role"] for r in conn.execute("SELECT role FROM user_role WHERE user_id=%s", (user_id,))]
    ents = [r["entitlement"] for r in
            conn.execute("SELECT entitlement FROM user_entitlement WHERE user_id=%s", (user_id,))]
    return Principal(user_id=user["user_id"], display_name=user["display_name"], roles=frozenset(roles),
                     entitlements=frozenset(ents), circle=user["circle"], channel=user["channel"],
                     session_id=session_id)


def login(conn, jwt_key: bytes, user_id: str, password: str) -> tuple[str, datetime, Principal]:
    """パスワードを確かめ、セッションを作り、JWT を返す。失敗は AuthError。"""
    row = conn.execute("SELECT password_hash, active FROM app_user WHERE user_id=%s", (user_id,)).fetchone()
    try:
        _hasher.verify(row["password_hash"] if row else _DUMMY_HASH, password)
        ok = bool(row)
    except (VerificationError, InvalidHashError):
        ok = False
    if not ok:
        raise AuthError("bad_credentials", user_id)
    if not row["active"]:
        raise AuthError("user_inactive", user_id)
    return _open_session(conn, jwt_key, user_id, {})


def demo_login(conn, jwt_key: bytes, user_id: str) -> tuple[str, datetime, Principal]:
    """パスワードを見ずにセッションを作る(合成データのデモ用の環境だけ。API の DEMO_LOGIN=on のときだけ呼ぶ)。
    監査記録の login に method=demo を残す。"""
    row = conn.execute("SELECT active FROM app_user WHERE user_id=%s", (user_id,)).fetchone()
    if not row:
        raise AuthError("bad_credentials", user_id)
    if not row["active"]:
        raise AuthError("user_inactive", user_id)
    return _open_session(conn, jwt_key, user_id, {"method": "demo"})


def demo_users(conn) -> list[dict[str, Any]]:
    """デモのログインの選択肢: 使える利用者と役割。"""
    rows = conn.execute(
        """SELECT u.user_id, u.display_name, COALESCE(array_agg(r.role ORDER BY r.role) FILTER (WHERE r.role IS NOT NULL), '{}') AS roles
           FROM app_user u LEFT JOIN user_role r ON r.user_id = u.user_id
           WHERE u.active GROUP BY u.user_id, u.display_name ORDER BY u.user_id""").fetchall()
    return [{"user_id": r["user_id"], "display_name": r["display_name"], "roles": list(r["roles"])} for r in rows]


def _open_session(conn, jwt_key: bytes, user_id: str, detail: dict[str, Any]) -> tuple[str, datetime, Principal]:
    session_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc)
    expires = now + timedelta(hours=SESSION_HOURS)
    conn.execute("INSERT INTO session (session_id, user_id, expires_at) VALUES (%s,%s,%s)",
                 (session_id, user_id, expires))
    token = jwt.encode({"sub": user_id, "sid": session_id, "iat": int(now.timestamp()),
                        "exp": int(expires.timestamp())}, jwt_key, algorithm=_ALG)
    principal = _load_principal(conn, user_id, session_id)
    assert principal is not None
    audit.write(conn, actor=user_id, roles=principal.roles, event="login", outcome="allowed",
                object_type="session", object_id=session_id, detail=detail or None)
    return token, expires, principal


def authenticate(conn, jwt_key: bytes, token: str) -> Principal:
    """JWT から利用者を決める。セッション、利用者、役割は毎回 PostgreSQL から読み直す(覚えておかない)。"""
    try:
        claims = jwt.decode(token, jwt_key, algorithms=[_ALG], options={"require": ["sub", "sid", "exp"]})
    except jwt.PyJWTError as exc:
        raise AuthError("invalid_token") from exc
    user_id, session_id = str(claims["sub"]), str(claims["sid"])
    try:
        uuid.UUID(session_id)
    except ValueError as exc:
        raise AuthError("invalid_token") from exc
    sess = conn.execute("SELECT user_id, expires_at, revoked_at FROM session WHERE session_id=%s",
                        (session_id,)).fetchone()
    if not sess or sess["user_id"] != user_id:
        raise AuthError("session_unknown", user_id)
    if sess["revoked_at"] is not None:
        raise AuthError("session_revoked", user_id)
    if sess["expires_at"] <= datetime.now(timezone.utc):
        raise AuthError("session_expired", user_id)
    principal = _load_principal(conn, user_id, session_id)
    if principal is None:
        raise AuthError("user_inactive", user_id)
    return principal


def logout(conn, principal: Principal) -> None:
    conn.execute("UPDATE session SET revoked_at = now() WHERE session_id=%s AND revoked_at IS NULL",
                 (principal.session_id,))
    audit.write(conn, actor=principal.user_id, roles=principal.roles, event="logout", outcome="allowed",
                object_type="session", object_id=principal.session_id)


# --- 管理(security_admin) ---

def grant_role(conn, actor: Principal, user_id: str, role: str) -> bool:
    if role not in ROLES:
        raise ValueError("unknown role")
    if user_id == actor.user_id:       # 自分に役割を足すことはできない(別の security_admin が行う)
        raise Denied("role.manage", "self_grant", "user", user_id, {"role": role})
    if not conn.execute("SELECT 1 FROM app_user WHERE user_id=%s", (user_id,)).fetchone():
        return False
    conn.execute("INSERT INTO user_role (user_id, role) VALUES (%s,%s) ON CONFLICT DO NOTHING", (user_id, role))
    audit.write(conn, actor=actor.user_id, roles=actor.roles, event="role_granted", outcome="allowed",
                object_type="user", object_id=user_id, detail={"role": role})
    return True


def revoke_role(conn, actor: Principal, user_id: str, role: str) -> bool:
    """役割を外す。次のリクエストから効く(リクエストごとに読み直しているため)。"""
    cur = conn.execute("DELETE FROM user_role WHERE user_id=%s AND role=%s", (user_id, role))
    audit.write(conn, actor=actor.user_id, roles=actor.roles, event="role_revoked", outcome="allowed",
                object_type="user", object_id=user_id, detail={"role": role, "removed": cur.rowcount})
    return cur.rowcount > 0


def revoke_sessions(conn, actor: Principal, user_id: str) -> int:
    cur = conn.execute("UPDATE session SET revoked_at = now() WHERE user_id=%s AND revoked_at IS NULL",
                       (user_id,))
    audit.write(conn, actor=actor.user_id, roles=actor.roles, event="session_revoked", outcome="allowed",
                object_type="user", object_id=user_id, detail={"sessions": cur.rowcount})
    return cur.rowcount


def create_user(conn, user_id: str, display_name: str, password: str, roles: list[str],
                entitlements: list[str] | None = None, circle: str | None = None,
                channel: str | None = None) -> None:
    """利用者を作る(あれば上書き)。種まきとテスト用。"""
    conn.execute(
        """INSERT INTO app_user (user_id, display_name, password_hash, circle, channel, active)
           VALUES (%s,%s,%s,%s,%s,true)
           ON CONFLICT (user_id) DO UPDATE SET display_name=EXCLUDED.display_name,
               password_hash=EXCLUDED.password_hash, circle=EXCLUDED.circle, channel=EXCLUDED.channel,
               active=true""",
        (user_id, display_name, hash_password(password), circle, channel))
    conn.execute("DELETE FROM user_role WHERE user_id=%s", (user_id,))
    conn.execute("DELETE FROM user_entitlement WHERE user_id=%s", (user_id,))
    for role in roles:
        conn.execute("INSERT INTO user_role (user_id, role) VALUES (%s,%s)", (user_id, role))
    for ent in entitlements or []:
        conn.execute("INSERT INTO user_entitlement (user_id, entitlement) VALUES (%s,%s)", (user_id, ent))


def user_view(principal: Principal) -> dict[str, Any]:
    return {"user_id": principal.user_id, "display_name": principal.display_name,
            "roles": sorted(principal.roles), "entitlements": sorted(principal.entitlements),
            "circle": principal.circle, "channel": principal.channel}
