"""API の入力の形。型と範囲をここで確かめる。知らない項目は断る。"""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from racopilot.auth.policy import ROLES, SUB_TOKEN_RE

SUB_TOKEN_PATTERN = SUB_TOKEN_RE.pattern
ID_PATTERN = r"^[A-Za-z0-9_.:-]{1,64}$"
TOKEN_PATTERN = r"^[A-Za-z0-9_.\-]{4,80}$"
USER_PATTERN = r"^[A-Za-z0-9_.-]{1,64}$"
IDEMPOTENCY_KEY_PATTERN = r"^[A-Za-z0-9._:-]{8,128}$"


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)


class DemoLoginIn(Body):
    user_id: str = Field(pattern=USER_PATTERN)
    passphrase: str = Field(min_length=1, max_length=64)   # 全員共通の合言葉(Settings.demo_passphrase)


class LoginIn(Body):
    user_id: str = Field(pattern=USER_PATTERN)
    password: str = Field(min_length=1, max_length=256)


class ConfirmIn(Body):
    cause: str = Field(min_length=1, max_length=200)


class WithdrawIn(Body):
    reason: str = Field(min_length=10, max_length=500)


class AssignIn(Body):
    user_id: str | None = Field(pattern=USER_PATTERN)       # null で担当を外す


class MergeIn(Body):
    into: str = Field(pattern=ID_PATTERN)
    reason: str = Field(min_length=10, max_length=500)


class SplitIn(Body):
    control: str | None = Field(default=None, pattern=r"^[A-Z_]{1,40}$")
    dims: dict[str, str] = Field(default_factory=dict, max_length=8)
    reason: str = Field(min_length=10, max_length=500)

    @model_validator(mode="after")
    def _some_condition(self) -> "SplitIn":
        if not self.control and not self.dims:
            raise ValueError("control か dims のどちらかが要る")
        for k, v in self.dims.items():
            if not k.replace("_", "").isalpha() or not k.islower() or len(k) > 32 or not 0 < len(v) <= 100:
                raise ValueError("dims は小文字の列名と、100 字までの値")
        return self


class NoteIn(Body):
    text: str = Field(min_length=10, max_length=4000)


class CloseIn(Body):
    note: str = Field(min_length=10, max_length=1000)


class ExplainIn(Body):
    question: str | None = Field(default=None, min_length=1, max_length=1000)
    date_from: date | None = Field(default=None, strict=False)
    date_to: date | None = Field(default=None, strict=False)
    session_id: str | None = Field(default=None, pattern=r"^[0-9a-f-]{36}$")

    @model_validator(mode="after")
    def _order(self):
        if self.date_from and self.date_to and self.date_from > self.date_to:
            raise ValueError("date_from は date_to 以前にする")
        return self


class EvidenceIn(Body):
    type: str = Field(min_length=1, max_length=40, pattern=r"^[a-z_]+$")
    ref: str = Field(min_length=1, max_length=200)
    note: str = Field(default="", max_length=500)


class AdjustmentIn(Body):
    kind: Literal["credit", "tariff_rollback", "settlement_hold"]
    scope: Literal["single", "bulk"]
    reason: str = Field(min_length=10, max_length=1000)
    rollback_plan: str = Field(min_length=10, max_length=1000)
    evidence: list[EvidenceIn] = Field(min_length=1, max_length=20)
    sub_token: str | None = Field(default=None, pattern=SUB_TOKEN_PATTERN)
    incident_id: str | None = Field(default=None, pattern=ID_PATTERN)
    amount: Decimal | None = Field(default=None, gt=0, le=100000, decimal_places=2, strict=False)
    amount_mode: Literal["fixed", "overcharged"] = "fixed"
    tariff_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_.-]{1,32}$")
    to_version: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_.-]{1,32}$")
    partner_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_.-]{1,32}$")
    usage_date: date | None = Field(default=None, strict=False)
    # 単発の補償で、インシデントの取りすぎ(一括の補償)とは別件だと明示する(お詫び、別の問題の補償など)
    separate: bool = False

    @model_validator(mode="after")
    def _separate_only_single(self) -> "AdjustmentIn":
        if self.separate and (self.kind, self.scope) != ("credit", "single"):
            raise ValueError("separate は単発の補償だけ")
        return self


class DecisionIn(Body):
    comment: str = Field(default="", max_length=500)


class ReverseIn(Body):
    reason: str = Field(min_length=10, max_length=500)


class UnmaskIn(Body):
    token: str = Field(pattern=TOKEN_PATTERN)
    reason: str = Field(min_length=10, max_length=500)


class CopilotSessionIn(Body):
    scope_type: Literal["incident", "subscriber"]
    scope_id: str = Field(pattern=ID_PATTERN)


class CopilotMessageIn(Body):
    message: str = Field(min_length=1, max_length=4000)


class RoleIn(Body):
    role: Literal[ROLES]  # type: ignore[valid-type]
