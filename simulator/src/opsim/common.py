"""共通のユーティリティ。場所、時刻、金額、乱数。"""

from __future__ import annotations

import calendar
import random
import time
from pathlib import Path

# 期間: 2026-12-13 で終わる連続14日(UTC)。
END_DATE = "2026-12-13"
DAYS = 14
CLEAN_DAYS = 10  # 先頭10日は「ふだん」。インシデントは最後の4日。
DAY = 86400

# 精算ファイルは利用日の翌日 02:00 UTC に届く(送出の時刻を決める規則)。
SETTLEMENT_DELAY_S = DAY + 2 * 3600

SERVICES = ("voice", "sms", "data", "roaming")
# rating_group → (service, unit)
RATING_GROUPS = {
    "local": ("voice", "sec"),
    "std": ("voice", "sec"),
    "sms": ("sms", "count"),
    "default": ("data", "KB"),
    "zr-social": ("data", "KB"),
    "zr-edu": ("data", "KB"),
    "roam-voice": ("roaming", "sec"),
    "roam-data": ("roaming", "KB"),
    "roam-sms": ("roaming", "count"),
}


def repo_root() -> Path:
    """`docs/reference/contracts.md` がある階層を探す。見つからなければ今の場所。"""
    here = Path(__file__).resolve()
    for p in here.parents:
        if (p / "docs" / "reference" / "contracts.md").exists():
            return p
    return Path.cwd()


def resolve(path: str | Path) -> Path:
    """相対パスはリポジトリの根から解釈する(simulator/ の中で実行しても同じ場所になる)。"""
    p = Path(path)
    return p if p.is_absolute() else repo_root() / p


def sub_rng(seed: int, name: str) -> random.Random:
    """用途ごとに独立した乱数。文字列の種は実行ごとに変わらない。"""
    return random.Random(f"{seed}/{name}")


def to_epoch(s: str) -> int:
    """`YYYY-MM-DDTHH:MM:SSZ` または `YYYY-MM-DD` を UTC の秒に。"""
    if len(s) == 10:
        return calendar.timegm(time.strptime(s, "%Y-%m-%d"))
    return calendar.timegm(time.strptime(s, "%Y-%m-%dT%H:%M:%SZ"))


def ts(epoch: int) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(epoch))


def ymd(epoch: int, sep: str = "") -> str:
    return time.strftime(f"%Y{sep}%m{sep}%d", time.gmtime(epoch))


def window(end_date: str = END_DATE, days: int = DAYS) -> tuple[int, int]:
    """期間の [開始, 終了)。"""
    end = to_epoch(end_date) + DAY
    return end - days * DAY, end


def money(paise: int) -> str:
    """整数のパイサを小数2桁の文字列に。金額は内部ではすべて整数で持つ。"""
    sign = "-" if paise < 0 else ""
    p = abs(paise)
    return f"{sign}{p // 100}.{p % 100:02d}"


def to_paise(s: str) -> int:
    s = s.strip()
    neg = s.startswith("-")
    if neg:
        s = s[1:]
    whole, _, frac = s.partition(".")
    v = int(whole or "0") * 100 + int((frac + "00")[:2])
    return -v if neg else v


def luhn_check_digit(digits: str) -> str:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2 == 0:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return str((10 - total % 10) % 10)
