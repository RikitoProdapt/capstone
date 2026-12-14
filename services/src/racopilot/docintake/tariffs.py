"""タリフ PDF を読む(clear zone)。決まりは TARIFF_LAYOUT.md。

読めない PDF は `TariffRejected(理由の符号)` を上げる。例外の文とログに PDF の中身は入れない。
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SERVICES = ("voice", "sms", "data", "roaming")
# pypdf は壊れた PDF の先頭の数バイトを警告に書く。中身をログに出さないよう、pypdf の警告は止める。
logging.getLogger("pypdf").setLevel(logging.CRITICAL)


class TariffRejected(Exception):
    """決まりに合わない PDF。`reason` は符号だけ(中身を含めない)。"""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


@dataclass
class TariffDoc:
    tariff_id: str
    doc_version: int                     # 整数にした版(並べ替え用)。書いてあるとおりの版は version_label
    effective_from: datetime
    name: str
    circles: list[str]
    pack_price: float | None
    rates: list[dict[str, Any]]
    zero_rated_groups: list[str]
    source_doc: str
    clauses: list[dict[str, Any]] = field(default_factory=list)      # {clause_id, page, text}
    rates_page: int = 1
    version_label: str = ""

    def message(self) -> dict[str, Any]:
        """`ra.tariff` の値。"""
        return {
            "tariff_id": self.tariff_id, "doc_version": self.doc_version,
            "effective_from": self.effective_from.strftime("%Y-%m-%dT%H:%M:%SZ"), "name": self.name,
            "circles": self.circles, "pack_price": self.pack_price, "rates": self.rates,
            "zero_rated_groups": self.zero_rated_groups, "source_doc": self.source_doc, "clauses": self.clauses,
        }


def _field(text: str, labels: str, value: str = r"(.+?)") -> str | None:
    m = re.search(rf"^[ \t]*(?:{labels})[ \t]*[:：]?[ \t]*{value}[ \t]*$", text, re.I | re.M)
    return m.group(1).strip() if m else None


def _list_field(text: str, labels: str) -> str | None:
    """カンマ区切りの項目。行末がカンマなら、次の行に続いているものとして読む。"""
    m = re.search(rf"^[ \t]*(?:{labels})[ \t]*[:：]?[ \t]*(.+?)[ \t]*$", text, re.I | re.M)
    if not m:
        return None
    value, rest = m.group(1).strip(), text[m.end():].splitlines()
    for line in rest[1:]:
        if not value.endswith(","):
            break
        value += " " + line.strip()
    return value


def version_number(label: str) -> int:
    """版を整数にする(業務の置き場の列が整数のため)。`3` → 3、`4.3` → 4003。大小の順は保たれる。"""
    major, _, minor = label.partition(".")
    return int(major) * 1000 + int(minor) if minor else int(major)


def _split_list(value: str | None) -> list[str]:
    if not value or value.strip().lower() in ("none", "nil", "-", "n/a"):
        return []
    return [v for v in (p.strip() for p in re.split(r"[,;]", value)) if v]


_RATE = re.compile(r"\b(voice|sms|data|roaming)\s+([a-z][a-z0-9-]*)\s+([A-Za-z]+)\s+(\d+)\s+(\d+(?:\.\d+)?)(?![\w.])")
_TERMS = re.compile(r"^\s*terms\s+and\s+conditions\s*$", re.I)
_SUB = re.compile(r"^\s*(\d{1,2})\.(\d{1,2})\s+(\S.*)$")
_FLAT = re.compile(r"^\s*(\d{1,2})[.)]\s+(\S.*)$")
_HEAD = re.compile(r"^\s*(\d{1,2})[.)](?:\s+(\S.*))?$")


def parse_tariff_text(pages: list[str], source_doc: str) -> TariffDoc:
    """ページごとの文字から読む。"""
    text = "\n".join(pages)
    if not text.strip():
        raise TariffRejected("unreadable")
    tariff_id = _field(text, r"tariff\s+id", r"([A-Za-z0-9_-]{1,32})")
    if not tariff_id:
        raise TariffRejected("missing_tariff_id")
    version = _field(text, r"(?:document\s+)?version", r"v?(\d{1,5}(?:\.\d{1,3})?)")
    if version is None:
        raise TariffRejected("missing_version")
    raw_effective = _field(text, r"effective\s+from", r"(\S+(?:[ T]\S+)?)")
    if raw_effective is None:
        raise TariffRejected("missing_effective_from")
    try:
        effective = datetime.fromisoformat(raw_effective.replace("Z", "+00:00"))
    except ValueError:
        raise TariffRejected("bad_effective_from") from None
    effective = effective.replace(tzinfo=timezone.utc) if effective.tzinfo is None else effective.astimezone(timezone.utc)
    name = (_field(text, r"(?:tariff\s+|plan\s+)?name")
            or _field(text, r"prepaid\s+tariff\s+document[ \t]*[:：]") or tariff_id)
    price = _field(text, r"pack\s+price", r"(?:rs\.?|inr|₹)?[ \t]*(\d+(?:\.\d+)?)")
    circles = _split_list(_list_field(text, r"circles|service\s+areas"))
    zero_rated = _split_list(_list_field(text, r"zero[- ]rated(?:\s+rating)?\s+groups?"))

    # 料金表: 見出しの行から、条項の見出しまで
    rates: list[dict[str, Any]] = []
    rates_page = 1
    seen: set[str] = set()
    for page_no, page in enumerate(pages, start=1):
        cut = re.search(r"^\s*terms\s+and\s+conditions\s*$", page, re.I | re.M)
        region = page[:cut.start()] if cut else page
        for m in _RATE.finditer(region):
            service, group, unit, size, unit_price = m.groups()
            if group in seen:
                raise TariffRejected("duplicate_rate")
            if int(size) <= 0:
                raise TariffRejected("bad_rate")
            if not rates:
                rates_page = page_no
            seen.add(group)
            rates.append({"service": service, "rating_group": group, "unit": unit, "unit_size": int(size),
                          "price_per_unit": float(unit_price)})
        if cut:
            break
    if not rates:
        raise TariffRejected("no_rates")

    doc = TariffDoc(tariff_id=tariff_id, doc_version=version_number(version), version_label=version,
                    effective_from=effective, name=name,
                    circles=circles, pack_price=float(price) if price is not None else None, rates=rates,
                    zero_rated_groups=zero_rated, source_doc=source_doc, rates_page=rates_page)
    doc.clauses = _parse_clauses(pages, f"{tariff_id}-v{version}")
    return doc


def _parse_clauses(pages: list[str], prefix: str) -> list[dict[str, Any]]:
    lines: list[tuple[int, str]] = []
    started = False
    for page_no, page in enumerate(pages, start=1):
        for line in page.splitlines():
            if not started:
                started = bool(_TERMS.match(line))
                continue
            if line.strip():
                lines.append((page_no, line.strip()))
    sub_style = any(_SUB.match(line) and _SUB.match(line).group(2) == "1" for _, line in lines)
    clauses: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    section_title = ""
    last = (0, 0)

    def close() -> None:
        nonlocal current
        if current is not None:
            current["text"] = re.sub(r"\s+", " ", current["text"]).strip()
            clauses.append(current)
            current = None

    for page_no, line in lines:
        if sub_style:
            m = _SUB.match(line)
            if m:
                major, minor = int(m.group(1)), int(m.group(2))
                in_order = (major == last[0] and minor == last[1] + 1) or (major == last[0] + 1 and minor == 1)
                if in_order:
                    close()
                    last = (major, minor)
                    head = f"[{section_title}] " if section_title else ""
                    current = {"clause_id": f"{prefix}-{major}.{minor}", "page": page_no, "text": head + m.group(3)}
                    continue
            m = _HEAD.match(line)
            if m and int(m.group(1)) == last[0] + 1:
                close()                                   # 節の見出し。次の項の本文の前に付ける
                section_title = (m.group(2) or "").strip()
                continue
        else:
            m = _FLAT.match(line)
            if m and int(m.group(1)) == last[0] + 1:
                close()
                last = (int(m.group(1)), 0)
                current = {"clause_id": f"{prefix}-{m.group(1)}", "page": page_no, "text": m.group(2)}
                continue
        if current is not None:
            current["text"] += " " + line
    close()
    return clauses


def parse_tariff_pdf(path: str | Path) -> TariffDoc:
    from pypdf import PdfReader

    path = Path(path)
    try:
        reader = PdfReader(str(path))
        pages = [page.extract_text() or "" for page in reader.pages]
    except Exception:  # noqa: BLE001 壊れた PDF の例外は種類が多い。中身を出さずに拒否にまとめる
        raise TariffRejected("unreadable") from None
    return parse_tariff_text(pages, path.name)


def rates_as_text(doc: TariffDoc) -> str:
    """料金表を、検索と引用に使える文にする。"""
    lines = [f"Rate table of {doc.name} ({doc.tariff_id}), document version {doc.version_label}, "
             f"effective from {doc.effective_from.strftime('%Y-%m-%d')}."]
    for r in doc.rates:
        zero = " (zero-rated: charged 0.00)" if r["rating_group"] in doc.zero_rated_groups else ""
        lines.append(f"{r['service']} / {r['rating_group']}: {r['price_per_unit']:.2f} per {r['unit_size']} "
                     f"{r['unit']}{zero}.")
    lines.append("Zero-rated groups: " + (", ".join(doc.zero_rated_groups) or "none") + ".")
    lines.append("Charge = ceil(quantity / unit size) x price per unit.")
    return " ".join(lines)
