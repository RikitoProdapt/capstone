"""外に出す文の検査。LLM に送る文、LLM から返った文、監査記録や足跡の属性に、平文の識別子が無いかを見る。

ここは平文を「見つけて止める」だけで、平文を作らないし、覚えない。
見つけたときに返すのは種類と件数だけで、値そのものは返さない(記録に残さないため)。
"""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from decimal import Decimal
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
    # 区切りで分けた番号(Aadhaar 2345 6789 0123、IMEI 35-209900-176148-1、982 001 2345)。合わせて10桁以上のものだけ
    # (_MIN_DIGITS)。3桁以上の組でつなぐので、日付(2026-12-17)や時刻には当たらない
    "digits_grouped": re.compile(r"(?<![\w.:/(-])\+?\(?\d{2,}\)?(?:[ .-]{1,2}\(?\d{3,}\)?)+(?!\w)"),
    # 区切りで分けた IMSI(404-20-0123456789)
    "imsi_spaced": re.compile(r"(?<![\w.])40[45][ .-]?\d{2}[ .-]?\d{9,10}(?!\w)"),
    # 語の付いた緯度・経度(lat=19.07601)
    "coordinates_labeled": re.compile(r"(?i)(?<![a-z])(?:lat|latitude|lon|lng|longitude)\s*[=:]\s*-?\d{1,3}\.\d{3,}"),
    # 身分証の番号(voter ID、passport、運転免許)。語と番号の組で見る
    "id_document": re.compile(r"(?i)(?<![a-z])(?:voter\s*id|epic|passport|driving\s*licen[cs]e|licen[cs]e)\s*"
                              r"(?:(?:no|number|card)\.?\s*)?(?:is\s+)?[:#-]?\s*[a-z]{1,3}[0-9a-z-]{5,18}[0-9]"),
    "pan": re.compile(r"(?i)\b[A-Z]{5}[0-9]{4}[A-Z]\b"),
    "secret": re.compile(r"(?i)\b(?:api[_-]?key|password|passwd|secret)\s*[=:]\s*(?!\[REMOVED\])[^\s\"',}]+"),
    "bearer": re.compile(r"(?i)\bbearer\s+(?!\[REMOVED\])[A-Za-z0-9._~+/-]{8,}"),
    "api_key": re.compile(r"\bsk[-_][A-Za-z0-9_-]{16,}"),
    "jwt": re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"),
    # URL の中の利用者とパスワード(https://user:pass@host)
    "url_userinfo": re.compile(r"(?i)\b[a-z][a-z0-9+.-]*://[^\s/@:]+:[^\s/@]+@"),
}


# 当たりと数えるのに要る数字の数(その種類の正規表現だけでは数えられないもの)
_MIN_DIGITS = {"digits_grouped": 10}


def _matches(kind: str, pattern: re.Pattern[str], text: str) -> list[re.Match[str]]:
    found = list(pattern.finditer(text))
    need = _MIN_DIGITS.get(kind)
    return [m for m in found if sum(c.isdigit() for c in m.group(0)) >= need] if need else found


# UUID(是正や会話の ID)は検査の対象から外す。末尾の12桁が数字だけになることがあり、番号と見分けがつかないため。
_UUID = re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b")


_LETTERS = "abcdefghijklmnop"


def letter_digest(text: str, n: int = 10) -> str:
    """`text` のハッシュを英字(a〜p、16進の1桁を1文字)だけで書いたもの。ハッシュから ID を作るときに使う。

    16進で書くと、たまたま数字だけが並んだとき(10桁なら約1%)に番号に見え、この検査がその ID を含む答えを止める。
    英字だけなら、この検査のどの形(番号、IP、PAN)にも当たらない。"""
    digest = hashlib.sha256(text.encode("utf-8")).digest()
    return "".join(_LETTERS[b >> 4] + _LETTERS[b & 15] for b in digest)[:n]


def passes(text: str) -> bool:
    """`text` がこの検査に当たらないか(ID を受け入れる前の確かめに使う)。"""
    return not OutboundGuard().scan(text)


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
            n = len(_matches(kind, pattern, text))
            if n:
                hits.append(GuardHit(kind, n))
        if self._extra:
            lowered = text.lower()
            n = sum(1 for v in self._extra if v.lower() in lowered)
            if n:
                hits.append(GuardHit("seeded_value", n))
        return hits

    def scan_obj(self, obj: Any) -> list[GuardHit]:
        """入れ子の値の、文字列1つ1つ(値もキーも)を検査する。

        JSON にまとめた1本の文字列を検査してはいけない。改行が `\\n` の2文字になり、その `n` が直前の
        「語の文字」に見えて、行の頭にある番号を見逃す。文字列の中身が JSON(ツールの結果)なら、開いて中も見る。
        バックスラッシュの書き方(`\\n`、`\\u0039` など)が文字のまま残っている文字列は、戻した形でも見る。
        """
        totals: dict[str, int] = {}
        for text in strings_of(obj):
            for hit in self.scan(text):
                totals[hit.kind] = totals.get(hit.kind, 0) + hit.count
        return [GuardHit(k, n) for k, n in totals.items()]

    def redact(self, text: str) -> str:
        """当たった箇所を [REMOVED] に置き換える。監査記録と会話の保存に使う。"""
        parts = re.split(f"({_UUID.pattern})", text)
        for i in range(0, len(parts), 2):      # 奇数番目は UUID。そのまま残す
            out = parts[i]
            for kind, pattern in _PATTERNS.items():
                for m in reversed(_matches(kind, pattern, out)):
                    out = out[:m.start()] + "[REMOVED]" + out[m.end():]
            for v in self._extra:
                out = re.sub(re.escape(v), "[REMOVED]", out, flags=re.I)
            parts[i] = out
        return "".join(parts)

    def redact_typed(self, text: str) -> str:
        """人が打った文(原因、理由、コメント、メモ)を保存する前に。`redact` に加えて、区切りを問わず数字が10個以上
        つながる所(98 76 50 12 34、98:76:50:12:34、x_9876501234 など)を消す。日付と時刻は数えない。"""
        return redact_number_runs(self.redact(text))

    def redact_obj(self, obj: Any) -> Any:
        if isinstance(obj, str):
            return self.redact(obj)
        if isinstance(obj, dict):
            return {str(k): self.redact_obj(v) for k, v in obj.items()}
        if isinstance(obj, (list, tuple)):
            return [self.redact_obj(v) for v in obj]
        return obj


_ESCAPE = re.compile(r"\\(?:u([0-9a-fA-F]{4})|([nrtbf/\\\"]))")
_ESCAPED_CHAR = {"n": "\n", "r": "\r", "t": "\t", "b": " ", "f": " ", "/": "/", "\\": "\\", '"': '"'}
_MAX_DEPTH = 6


def _unescape(text: str) -> str:
    return _ESCAPE.sub(lambda m: chr(int(m.group(1), 16)) if m.group(1) else _ESCAPED_CHAR[m.group(2)], text)


def strings_of(obj: Any, _depth: int = 0) -> Iterable[str]:
    """検査する文字列を1つずつ返す。値、キー、JSON の文字列の中身、書き方を戻した形。"""
    plain = to_plain(obj) if _depth == 0 else obj
    if isinstance(plain, str):
        yield plain
        if _depth < _MAX_DEPTH:
            stripped = plain.strip()
            if stripped[:1] in ("{", "[", '"'):
                try:
                    inner = json.loads(stripped)
                except ValueError:
                    inner = None
                if inner is not None and inner != plain:
                    yield from strings_of(inner, _depth + 1)
            if "\\" in plain:
                plainer = _unescape(plain)
                if plainer != plain:
                    yield from strings_of(plainer, _depth + 1)
    elif isinstance(plain, dict):
        for k, v in plain.items():
            yield from strings_of(str(k), _depth + 1)
            yield from strings_of(v, _depth + 1)
    elif isinstance(plain, (list, tuple)):
        for v in plain:
            yield from strings_of(v, _depth + 1)
    # 数値(int、float)は見ない。識別子は取り込みの時点でトークン(文字列)になり、ストアに数値のまま入ることは無い。
    # ツールの結果の数値は量・件数・金額で、本番の規模では 10 桁を超えるのがふつう(1日の利用は約 15 億件。不正の
    # 通信量は KB で 11 桁)。数値を番号とみなすと、正しい集計の答えを止めてしまう。redact_obj も数値には触れない。
    # 文字列は、JSON に見えても生のまま見る(LLM が文に書いた "[9820012345]" を通さないため)。


def to_plain(obj: Any) -> Any:
    if obj is None or isinstance(obj, (str, int, float, bool)):
        return obj
    if isinstance(obj, Decimal):          # ストアの金額・量。数値として扱う(文字列にしない)
        return float(obj)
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


# 数えないもの(先に外して、並びを切る): 正しい日付と時刻、桁区切りのカンマを付けた金額
_HOLD_OUT = re.compile(
    # 2026-12-17、2026-12-17T10:20:30Z
    r"(?<![0-9])(?:19|20)[0-9]{2}-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12][0-9]|3[01])"
    r"(?:[T ](?:[01][0-9]|2[0-3]):[0-5][0-9](?::[0-5][0-9](?:\.[0-9]{1,6})?)?(?:Z|[+-][0-9]{2}:[0-9]{2})?)?(?![0-9])"
    # 17/12/2026、17-12-2026
    r"|(?<![0-9])(?:0?[1-9]|[12][0-9]|3[01])[/-](?:0?[1-9]|1[0-2])[/-](?:19|20)[0-9]{2}(?![0-9])"
    # 20261212、20261212_000001(ファイル名や記録の、区切りの無い日付と、続く通し番号・時刻)
    r"|(?<![0-9])20[0-9]{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12][0-9]|3[01])(?:[_T-][0-9]{4,6})?(?![0-9])"
    # 10:30、10:30:15
    r"|(?<![0-9:])(?:[01][0-9]|2[0-3]):[0-5][0-9](?::[0-5][0-9])?(?![0-9:])"
    # 金額: Rs 1,00,00,000、₹12,345,678、1,00,00,000.00(通貨の印か小数のあるものだけ。無ければ番号かもしれない)
    r"|(?:(?<=Rs )|(?<=Rs\.)|(?<=Rs\. )|(?<=INR )|(?<=₹)|(?<=₹ ))(?:[0-9]{1,3}(?:,[0-9]{2})*,[0-9]{3}|[0-9]{1,3}(?:,[0-9]{3})+)"
    r"(?:\.[0-9]{1,2})?(?![0-9,])"
    r"|(?<![0-9,])(?:[0-9]{1,3}(?:,[0-9]{2})*,[0-9]{3}|[0-9]{1,3}(?:,[0-9]{3})+)\.[0-9]{1,2}(?![0-9,])")
# 数字を、1〜2文字の区切り(空白、記号)でつないだ並び。「, 」(カンマと空白)は並べた数の区切りとみなして切る
_SEP = (r"(?:[\s\-_.:/()+*#|'\"~;=\[\]\\·\u2010-\u2015\u2212\u2027\u30fb]{1,2}|,(?! )"
        r"|[^\S\n]+[\-\u2010-\u2015\u2212][^\S\n]+)")
_NUMBER_RUN = re.compile(rf"[0-9](?:{_SEP}?[0-9])*")


def _plain(text: str) -> str:
    """見えない書式文字(ゼロ幅の空白など)を除き、全角や各国の数字を ASCII の数字にそろえる。"""
    text = unicodedata.normalize("NFKC", text)
    return "".join(str(unicodedata.decimal(c)) if c.isdecimal() and not c.isascii() else c
                   for c in text if unicodedata.category(c) != "Cf")


def redact_number_runs(text: str) -> str:
    """数字が合わせて10個以上ある並びを `[REMOVED]` にする。日付・時刻・桁区切りの金額は数えない。

    人が自然に書く番号の形(続けて、空白・ハイフン・ドットなどで区切って、+91 付き、各国の数字、見えない文字入り)を
    捕まえる。数字の間に英字を挟む、数を英単語で書く、何回かに分けて送る、といったわざと崩した形は捕まえない。"""
    if not text:
        return text
    stamps: list[str] = []

    def hold(m: re.Match[str]) -> str:      # 数えないものは、数字でも区切りでもない1文字(私用領域)に置いておく
        stamps.append(m.group(0))
        return chr(0xF0000 + len(stamps) - 1)
    held = _HOLD_OUT.sub(hold, _plain(text))
    out = _NUMBER_RUN.sub(lambda m: "[REMOVED]" if sum(c.isdigit() for c in m.group(0)) >= 10 else m.group(0), held)
    return "".join(stamps[ord(c) - 0xF0000] if 0xF0000 <= ord(c) < 0xF0000 + len(stamps) else c for c in out)


DEFAULT_GUARD = OutboundGuard()
