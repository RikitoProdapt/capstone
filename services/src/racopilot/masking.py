"""マスク。docs/reference/contracts.md 3章の規則そのもの。pipeline/ の Java 実装と同じ結果になること。

このモジュールを使ってよいのは clear zone のコンポーネント(docintake, vault, executor)だけ。
"""
from __future__ import annotations

import base64
import csv
import hashlib
import hmac
import re
import unicodedata
from pathlib import Path

_SEP = "\x1f"
REMOVED = "[REMOVED]"
NAME = "[NAME]"



def _ascii_digits(text: str) -> str:
    """ASCII でない十進の数字(デーヴァナーガリーなど)を ASCII に直す。番号の規則がそれらを見逃さないように。"""
    if text.isascii():
        return text
    return "".join(str(unicodedata.decimal(c)) if not c.isascii() and c.isdecimal() else c for c in text)

class Masker:
    def __init__(self, key: bytes, number_series: dict[str, str] | None = None,
                 cells: dict[str, tuple[str, str]] | None = None):
        self._key = key
        self._series = number_series or {}      # 先頭4桁 -> circle
        self._cells = cells or {}               # cell_id -> (cell_cluster, circle)

    @classmethod
    def from_files(cls, key: bytes, ref_dir: str | Path) -> "Masker":
        """参照表(`number_series.csv`、`cells.csv`)を読んで作る。緯度経度は読み捨てる。"""
        ref = Path(ref_dir)
        series: dict[str, str] = {}
        cells: dict[str, tuple[str, str]] = {}
        path = ref / "number_series.csv"
        if path.exists():
            with path.open(encoding="utf-8", newline="") as f:
                for row in csv.DictReader(f):
                    if row.get("prefix4") and row.get("circle"):
                        series[row["prefix4"].strip()] = row["circle"].strip()
        path = ref / "cells.csv"
        if path.exists():
            with path.open(encoding="utf-8", newline="") as f:
                for row in csv.DictReader(f):
                    if row.get("cell_id"):
                        cells[row["cell_id"].strip()] = ((row.get("cell_cluster") or "C-000").strip(),
                                                         (row.get("circle") or "CIRCLE00").strip())
        return cls(key, series, cells)

    def h(self, domain: str, value: str, n: int = 12) -> str:
        digest = hmac.new(self._key, (domain + _SEP + value).encode("utf-8"), hashlib.sha256).digest()
        return base64.b32encode(digest).decode("ascii")[:n]

    @staticmethod
    def normalise_msisdn(raw: str) -> str | None:
        """数字だけにし、先頭の 91 か 0 を除いて10桁。10桁にならなければ None。"""
        digits = re.sub(r"[^0-9]", "", unicodedata.normalize("NFKC", raw or ""))
        if len(digits) == 12 and digits.startswith("91"):
            digits = digits[2:]
        elif len(digits) == 11 and digits.startswith("0"):
            digits = digits[1:]
        return digits if len(digits) == 10 else None

    def circle_of(self, msisdn10: str) -> str:
        return self._series.get(msisdn10[:4], "CIRCLE00")

    def msisdn(self, raw: str, circle: str | None = None) -> str | None:
        digits = self.normalise_msisdn(raw)
        if digits is None:
            return None
        return f"{digits[:2]}XX-{circle or self.circle_of(digits)}-SUB_{self.h('msisdn', digits)}"

    def imsi(self, raw: str) -> str:
        return "IMSI_" + self.h("imsi", re.sub(r"[^0-9]", "", raw))

    def imei(self, raw: str) -> str:
        return "IMEI_" + self.h("imei", re.sub(r"[^0-9]", "", raw))

    def account(self, raw: str) -> str:
        return "ACC_" + self.h("account", raw)

    def cell(self, raw: str) -> str:
        return "CELL_" + self.h("cell", raw)

    def cell_cluster(self, raw: str) -> str:
        return self._cells.get(raw, ("C-000", "CIRCLE00"))[0]

    def host(self, raw: str) -> str:
        return "NE_" + self.h("ne", raw.lower())

    def ipv4(self, raw: str) -> str:
        subnet = ".".join(raw.split(".")[:3])
        return f"NET_{self.h('subnet', subnet, 8)}.{self.h('host', raw, 4)}"

    # --- 自由文 ---
    # 1回の走査で左から順に置き換える。置き換えた後の文字列(トークン)を走査し直さないので、
    # トークンの中の数字や語がもう一度マスクされることはない。並びは優先順。
    _SCRUB = re.compile(
        r"""
        (?P<bearer>(?i:authorization)\s*[:=]\s*(?:(?i:basic|bearer|digest|negotiate)\s+)?
            |(?<![A-Za-z])(?i:bearer|basic)\s+(?=[A-Za-z0-9._~+/=-]{16,}))[^\s"',;]+
      | (?P<skkey>(?<![A-Za-z0-9])sk[-_][A-Za-z0-9_-]{16,}|\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,})
      | (?P<userinfo>(?i:[a-z][a-z0-9+.-]*://)[^\s/@:]+:)(?P<userpass>[^\s/@]+)(?=@)
      | (?P<secret>(?<![A-Za-z0-9_.-])["']?[A-Za-z0-9_.-]*(?i:api[_-]?key|password|passwd|pwd|secret|token|credential)
            [A-Za-z0-9_.-]*["']?\s*[=:]\s*)
            (?P<secretval>"[^"]*"|'[^']*'|[^\s,;&]+)
      | (?P<email>[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)
      | (?P<host>(?<![A-Za-z0-9.-])[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?(?:\.[A-Za-z0-9-]+)*\.opnet\.example(?![A-Za-z0-9-]))
      | (?P<stamp>(?<![0-9])(?:19|20)[0-9]{2}-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12][0-9]|3[01])
            (?:[T\ ][0-2][0-9]:[0-5][0-9](?::[0-5][0-9](?:\.[0-9]{1,6})?)?Z?)?(?![0-9]))
      | (?P<coords>(?<![0-9.])-?[0-9]{1,2}\.[0-9]{4,}\s*,\s*-?[0-9]{1,3}\.[0-9]{4,}(?![0-9]))
      | (?P<coordkey>(?<![A-Za-z])(?i:lat|latitude|lon|lng|longitude)\s*[=:]\s*)(?P<coordval>-?[0-9]{1,3}\.[0-9]{3,})
      | (?P<cell>(?<![A-Za-z0-9-])[A-Z]{2}-[A-Z]{3}-[0-9]{4,6}(?![A-Za-z0-9]))
      | (?P<iddoc>(?<![A-Za-z])(?i:voter\s*id|epic|passport|driving\s*licen[cs]e|licen[cs]e|dl)\s*
            (?:(?i:no|number|card)\.?\s*)?(?:(?i:is)\s+)?[:#\-]?\s*)(?P<iddocval>[A-Za-z]{1,3}[0-9A-Za-z\-]{5,18}[0-9])
      | (?P<ipv4>(?<![0-9.])[0-9]{1,3}(?:\.[0-9]{1,3}){3}(?![0-9]|\.[0-9]))
      | (?P<pan>(?<![A-Za-z0-9])(?i:[A-Z]{5}[0-9]{4}[A-Z])(?![A-Za-z0-9]))
      | (?P<digits>\+?\(?[0-9](?:[\ \-.()]{0,3}[0-9]){9,})
        """,
        re.X,
    )

    _OWN_TOKEN = re.compile(r"(?:[0-9]{2}XX-[A-Z0-9]+-SUB|IMSI|IMEI|ACC|CELL|NE)_[A-Z2-7]{12}|NET_[A-Z2-7]{8}\.[A-Z2-7]{4}")

    def scrub_text(self, text: str, known_names: list[str] | None = None) -> str:
        """自由文から平文を消す。苦情とログの本文に使う。

        - 秘密(`api_key=` `password=` `secret=` `token=` `Authorization: Bearer`)は値を `[REMOVED]`。
        - メールアドレスは `[REMOVED]`。`*.opnet.example` と IPv4 はトークン。
        - 数字が10個以上並ぶもの(間の空白とハイフンは数えない)は、10桁・0付き11桁・`+91` 付き12桁なら
          MSISDN のトークン、404/405 で始まる15桁なら IMSI のトークン、それ以外(12桁の Aadhaar を含む)は `[REMOVED]`。
        - PAN 形式は `[REMOVED]`。
        - `known_names`(苦情を出した加入者の氏名)は、氏名全体と、3文字以上の各語を `[NAME]`。
        - 日付と時刻(`2026-12-11T10:20:30Z` など)は数字の並びとして扱わず、そのまま残す。
        """
        text = _ascii_digits(unicodedata.normalize("NFKC", text or ""))
        names = known_names or []
        # 氏名は、置き換えなかった部分にだけ当てる(メールアドレスの中の氏名は、アドレスごと消える。
        # 作ったトークンの中の文字は氏名として扱わない)。
        out: list[str] = []
        pos = 0
        for m in self._SCRUB.finditer(text):
            out.append(self._scrub_names(text[pos:m.start()], names))
            out.append(self._replace(m))
            pos = m.end()
        out.append(self._scrub_names(text[pos:], names))
        return "".join(out)

    def _replace(self, m: re.Match[str]) -> str:
        kind = m.lastgroup
        if kind == "bearer":
            return m.group("bearer") + REMOVED
        if kind == "secretval":
            # `sub_token=<このシステムのトークン>` のような、既にマスク済みの値は残す
            if self._OWN_TOKEN.fullmatch(m.group("secretval")):
                return m.group(0)
            return m.group("secret") + REMOVED
        if kind in ("email", "pan", "coords", "skkey"):
            return REMOVED
        if kind == "userpass":
            return m.group("userinfo") + REMOVED
        if kind == "coordval":
            return m.group("coordkey") + REMOVED
        if kind == "iddocval":                 # 身分証の番号(voter ID、passport、運転免許)。語は残し、番号を消す
            return m.group("iddoc") + REMOVED
        if kind == "cell":
            return self.cell(m.group(0))
        if kind == "host":
            return self.host(m.group(0))
        if kind == "stamp":
            return m.group(0)
        if kind == "ipv4":
            if all(int(part) <= 255 for part in m.group(0).split(".")):
                return self.ipv4(m.group(0))
            return REMOVED
        raw = m.group(0)
        digits = re.sub(r"[^0-9]", "", raw)
        if len(digits) == 10 or (len(digits) == 11 and digits.startswith("0")) or (
                len(digits) == 12 and digits.startswith("91") and raw.startswith("+")):
            return self.msisdn(digits) or REMOVED
        if len(digits) == 15 and digits[:3] in ("404", "405"):
            return self.imsi(digits)
        return REMOVED

    @staticmethod
    def _scrub_names(text: str, names: list[str]) -> str:
        parts: set[str] = set()
        for name in names:
            name = unicodedata.normalize("NFKC", name or "").strip()
            if len(name) >= 3:
                parts.add(name)
            parts.update(p for p in re.split(r"[\s,.]+", name) if len(p) >= 3)
        # 長いものから先に置き換える(氏名全体 → 各語)
        for part in sorted(parts, key=len, reverse=True):
            pattern = r"(?<![A-Za-z0-9_])" + r"\s+".join(map(re.escape, part.split())) + r"(?![A-Za-z0-9_])"
            text = re.sub(pattern, NAME, text, flags=re.I)
        return text
