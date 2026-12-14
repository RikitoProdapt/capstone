"""外に出す文の検査。LLM に送る文、LLM から返った文、監査記録や足跡の属性に、平文の識別子が無いかを見る。

ここは平文を「見つけて止める」だけで、平文を作らないし、覚えない。
見つけたときに返すのは種類と件数だけで、値そのものは返さない(記録に残さないため)。
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Iterable

# 種類 -> 正規表現。トークン(98XX-CIRCLE07-SUB_…、IMSI_…、NET_….… など)には当たらない形にしてある。
_PATTERNS: dict[str, re.Pattern[str]] = {
    # 10桁以上の数字の並び(MSISDN、IMSI、IMEI、Aadhaar、口座番号)。前後が英数字や下線なら ID の一部とみなす
    "long_digits": re.compile(r"(?<![\w.])\+?\d{10,}(?![\w])"),
    # 区切りの入った電話番号(+91 98200 12345、98200-12345)
    "phone_spaced": re.compile(r"(?<![\w.])(?:\+?91[\s-]?)?[6-9]\d{4}[\s-]\d{5}(?![\w])"),
    "ipv4": re.compile(r"(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?![\w.])"),
    "email": re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}"),
    "hostname": re.compile(r"\b[a-z0-9][a-z0-9-]*(?:\.[a-z0-9-]+)*\.opnet\.example\b", re.I),
    # 平文のセル ID(MH-MUM-04512)
    "cell_id": re.compile(r"\b[A-Z]{2}-[A-Z]{3}-\d{4,6}\b"),
    # 緯度経度の組
    "coordinates": re.compile(r"(?<![\w.])-?\d{1,2}\.\d{4,}\s*,\s*-?\d{1,3}\.\d{4,}(?![\w.])"),
    "pan": re.compile(r"\b[A-Z]{5}[0-9]{4}[A-Z]\b"),
    "secret": re.compile(r"(?i)\b(?:api[_-]?key|password|passwd|secret)\s*[=:]\s*(?!\[REMOVED\])[^\s\"',}]+"),
    "bearer": re.compile(r"(?i)\bbearer\s+(?!\[REMOVED\])[A-Za-z0-9._~+/-]{8,}"),
    "api_key": re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"),
}


# UUID(是正や会話の ID)は検査の対象から外す。末尾の12桁が数字だけになることがあり、番号と見分けがつかないため。
_UUID = re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b")


@dataclass(frozen=True)
class GuardHit:
    kind: str
    count: int


class OutboundGuard:
    """`extra_values` は、試験で仕込んだ既知の平文の一覧(任意)。本番の設定には持たせない。"""

    def __init__(self, extra_values: Iterable[str] = ()):
        self._extra = tuple(v for v in extra_values if v and len(v) >= 4)

    def scan(self, text: str) -> list[GuardHit]:
        hits: list[GuardHit] = []
        text = _UUID.sub("<uuid>", text)
        for kind, pattern in _PATTERNS.items():
            n = sum(1 for _ in pattern.finditer(text))
            if n:
                hits.append(GuardHit(kind, n))
        if self._extra:
            lowered = text.lower()
            n = sum(1 for v in self._extra if v.lower() in lowered)
            if n:
                hits.append(GuardHit("seeded_value", n))
        return hits

    def scan_obj(self, obj: Any) -> list[GuardHit]:
        return self.scan(to_text(obj))

    def redact(self, text: str) -> str:
        """当たった箇所を [REMOVED] に置き換える。監査記録と会話の保存に使う。"""
        parts = re.split(f"({_UUID.pattern})", text)
        for i in range(0, len(parts), 2):      # 奇数番目は UUID。そのまま残す
            out = parts[i]
            for pattern in _PATTERNS.values():
                out = pattern.sub("[REMOVED]", out)
            for v in self._extra:
                out = re.sub(re.escape(v), "[REMOVED]", out, flags=re.I)
            parts[i] = out
        return "".join(parts)

    def redact_obj(self, obj: Any) -> Any:
        if isinstance(obj, str):
            return self.redact(obj)
        if isinstance(obj, dict):
            return {str(k): self.redact_obj(v) for k, v in obj.items()}
        if isinstance(obj, (list, tuple)):
            return [self.redact_obj(v) for v in obj]
        return obj


def to_text(obj: Any) -> str:
    """検査のために、入れ子の値(SDK のブロックも含む)を1本の文字列にする。"""
    return json.dumps(to_plain(obj), ensure_ascii=False, default=str)


def to_plain(obj: Any) -> Any:
    if obj is None or isinstance(obj, (str, int, float, bool)):
        return obj
    if isinstance(obj, dict):
        return {str(k): to_plain(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [to_plain(v) for v in obj]
    for attr in ("model_dump", "to_dict"):
        fn = getattr(obj, attr, None)
        if callable(fn):
            try:
                return to_plain(fn())
            except Exception:  # noqa: BLE001 変換できない型は下の経路で文字列にする
                break
    if hasattr(obj, "__dict__"):
        return {k: to_plain(v) for k, v in vars(obj).items() if not k.startswith("_")}
    return str(obj)


DEFAULT_GUARD = OutboundGuard()
