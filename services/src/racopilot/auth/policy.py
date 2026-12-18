"""権限の表と、判定の関数。docs/reference/contracts.md 7章。

権限の名前 -> その権限を持つ役割。表はデータで、判定は `enforce` だけが行う。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

ROLES = ("ra_analyst", "care_agent", "partner_agent", "retail_agent", "fraud_investigator",
         "approver_ops", "approver_finance", "security_admin")

_ANALYSTS = {"ra_analyst", "fraud_investigator"}
_APPROVERS = {"approver_ops", "approver_finance"}

PERMISSIONS: dict[str, frozenset[str]] = {k: frozenset(v) for k, v in {
    "incident.read": _ANALYSTS | _APPROVERS,
    "incident.confirm": _ANALYSTS,
    "incident.close": _ANALYSTS,
    "incident.assign": _ANALYSTS,
    "incident.merge": _ANALYSTS,
    "incident.restricted_notes": {"fraud_investigator"},
    "degree.read": _ANALYSTS,
    "impact.read": _ANALYSTS | _APPROVERS,
    "search.read": _ANALYSTS | {"care_agent"},
    "search.restricted": {"fraud_investigator"},
    "tariff.read": _ANALYSTS | _APPROVERS | {"care_agent", "partner_agent", "retail_agent"},
    # 加入者の請求(利用、チャージ、検査結果)。partner / retail は持たない
    "subscriber.bill": _ANALYSTS | {"care_agent"},
    "subscriber.usage": _ANALYSTS | {"care_agent"},
    "subscriber.location": _ANALYSTS | {"care_agent"},       # cell_cluster までの粗い位置
    "subscriber.recharge": _ANALYSTS | {"care_agent", "partner_agent", "retail_agent"},
    "traffic.aggregate": _ANALYSTS,
    "adjustment.propose": _ANALYSTS | {"care_agent"},
    "adjustment.read": _ANALYSTS | _APPROVERS | {"care_agent"},
    "adjustment.read_all": _ANALYSTS | _APPROVERS,
    "adjustment.approve": _APPROVERS,
    # 取り消しの「依頼」。依頼だけでは何も動かない。実行には adjustment.approve を持つ別の人の承認が要る
    "adjustment.reverse": _ANALYSTS | _APPROVERS,
    "copilot.incident": _ANALYSTS,
    "copilot.subscriber": _ANALYSTS | {"care_agent", "partner_agent", "retail_agent"},
    "audit.read": {"security_admin"},
    "role.manage": {"security_admin"},
    "ops.metrics": _ANALYSTS | _APPROVERS | {"security_admin"},
    "ops.traces": {"ra_analyst", "security_admin"},
}.items()}

# 役割ではなく、個別に付ける権限
ENTITLEMENT_PERMISSIONS: dict[str, str] = {"unmask": "unmask"}

# 担当の circle の加入者だけに絞る役割 / 担当の経路のチャージだけに絞る役割
CIRCLE_BOUND_ROLES = frozenset({"care_agent"})
CHANNEL_BOUND_ROLES = frozenset({"partner_agent", "retail_agent"})
_UNBOUND_SUBSCRIBER_ROLES = frozenset(_ANALYSTS)

SUB_TOKEN_RE = re.compile(r"^\d{2}XX-(CIRCLE\d{2})-SUB_[A-Z2-7]{12}$")


@dataclass(frozen=True)
class Principal:
    user_id: str
    display_name: str = ""
    roles: frozenset[str] = frozenset()
    entitlements: frozenset[str] = frozenset()
    circle: str | None = None
    channel: str | None = None
    session_id: str | None = None

    def has(self, permission: str) -> bool:
        if permission in ENTITLEMENT_PERMISSIONS.values():
            return any(ENTITLEMENT_PERMISSIONS.get(e) == permission for e in self.entitlements)
        return bool(self.roles & PERMISSIONS.get(permission, frozenset()))


@dataclass
class Denied(Exception):
    """拒否。外に返す文には対象の中身を入れない。`reason` は監査記録に書く。"""
    permission: str
    reason: str
    object_type: str | None = None
    object_id: str | None = None
    extra: dict = field(default_factory=dict)

    def __str__(self) -> str:  # 例外の文に対象の中身を出さない
        return f"denied: {self.permission} ({self.reason})"


def enforce(principal: Principal, permission: str, *, object_type: str | None = None,
            object_id: str | None = None) -> None:
    """判定はここだけ。持っていなければ Denied。"""
    if not principal.has(permission):
        raise Denied(permission, "role_missing", object_type, object_id)


def token_circle(sub_token: str) -> str | None:
    m = SUB_TOKEN_RE.match(sub_token or "")
    return m.group(1) if m else None


def enforce_subscriber(principal: Principal, permission: str, sub_token: str,
                       stored_circle: str | None) -> None:
    """加入者1人についての判定。役割の判定に加えて、担当の circle かを見る。

    circle はトークンの形から分かるが、それだけを信じない。ストアに持っている circle とも突き合わせる
    (トークンの circle の部分だけを書き換えた ID を通さないため)。
    """
    enforce(principal, permission, object_type="subscriber", object_id=sub_token)
    if principal.roles & _UNBOUND_SUBSCRIBER_ROLES:
        return
    if principal.roles & CIRCLE_BOUND_ROLES:
        circle = token_circle(sub_token)
        if not principal.circle or circle != principal.circle:
            raise Denied(permission, "other_circle", "subscriber", sub_token)
        if stored_circle != principal.circle:
            raise Denied(permission, "circle_not_verified", "subscriber", sub_token)
        return
    if principal.roles & CHANNEL_BOUND_ROLES:
        if not principal.channel:
            raise Denied(permission, "channel_missing", "subscriber", sub_token)
        return
    if permission == "unmask":     # unmask は役割と別。上のどの絞り込みにも当たらない利用者は権限だけで通す
        return
    raise Denied(permission, "no_subscriber_scope", "subscriber", sub_token)
