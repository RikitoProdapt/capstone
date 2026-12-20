"""苦情(`landing/complaints/*.txt|*.eml`)の取り込み(clear zone)。

苦情の本文は、外から来た信用できないデータとして扱う。ここでは文字として読んでマスクするだけで、
本文に書かれた指示には従わない(実行もしない)。後ろのコンポーネント(検索、copilot)にも「データ」として渡す。

マスク:
- ヘッダの `msisdn` → `sub_token`。メールのヘッダ(From、To、Message-ID など)は取り込まない。
- 本文は `Masker.scrub_text`(番号、メール、IP、ホスト名、Aadhaar、PAN、秘密)。
- 苦情を出した加入者の氏名・住所・口座番号(保管庫の KYC)を消す。
- 台帳に載っている氏名の語が2つ以上続く箇所(本人以外の氏名)も `[NAME]` にする。
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

from ..copilot.guard import DEFAULT_GUARD, letter_digest, passes
from ..masking import NAME, REMOVED, Masker
from ..vault import Vault

log = logging.getLogger(__name__)
_ID = re.compile(r"[A-Za-z0-9_.\-]{1,64}")
_LABEL = re.compile(r"[A-Za-z0-9_.\- ]{1,40}")
_HEADER = re.compile(r"^([A-Za-z][A-Za-z0-9_-]*)\s*:\s*(.*)$")
_WORD_RUN = re.compile(r"[^\W\d_]+(?:[ \t]+[^\W\d_]+)+")


@dataclass
class Complaint:
    doc_id: str
    title: str
    body: str
    plan: str | None
    circle: str | None
    doc_date: date | None
    sub_token: str | None
    source_ref: str


def parse_headers(text: str) -> tuple[dict[str, str], str]:
    """先頭のヘッダ行(`名前: 値`)と、空行の後ろの本文に分ける。"""
    head, sep, body = text.replace("\r\n", "\n").partition("\n\n")
    headers: dict[str, str] = {}
    for line in head.split("\n"):
        m = _HEADER.match(line)
        if m:
            headers.setdefault(m.group(1).lower(), m.group(2).strip())
    if not sep and not headers:
        return {}, text
    return headers, _decode_body(body, headers.get("content-transfer-encoding", ""))


def _decode_body(body: str, encoding: str) -> str:
    """メールの本文が base64 か quoted-printable なら戻す(符号化したまま保存すると、マスクの規則が中を見られない)。"""
    import base64
    import binascii
    import quopri
    enc = encoding.strip().lower()
    try:
        if enc == "base64":
            return base64.b64decode("".join(body.split()), validate=False).decode("utf-8", errors="replace")
        if enc == "quoted-printable":
            return quopri.decodestring(body.encode("utf-8")).decode("utf-8", errors="replace")
    except (binascii.Error, ValueError):
        return ""            # 戻せない本文は保存しない(符号化した平文を残さない)
    return body


def scrub_name_runs(text: str, vocabulary: set[str]) -> str:
    """台帳の氏名に出てくる語が、大文字始まりで2つ以上続く箇所を `[NAME]` にする。"""
    if not vocabulary:
        return text

    def replace(m: re.Match[str]) -> str:
        words = re.split(r"[ \t]+", m.group(0))
        out: list[str] = []
        run: list[str] = []

        def close() -> None:
            out.extend([NAME] if len(run) >= 2 else run)
            run.clear()

        for word in words:
            if word[:1].isupper() and word.lower() in vocabulary:
                run.append(word)
            else:
                close()
                out.append(word)
        close()
        return " ".join(out)

    return _WORD_RUN.sub(replace, text)


def _exact(text: str, value: str | None, replacement: str) -> str:
    value = (value or "").strip()
    if len(value) < 4:
        return text
    pattern = r"[\s,]+".join(re.escape(p) for p in re.split(r"[\s,]+", value) if p)
    return re.sub(pattern, replacement, text, flags=re.I)


def read_complaint(path: Path, masker: Masker) -> tuple[dict[str, str], str, str | None]:
    """ファイルを読み、(ヘッダ, 本文, sub_token) に分ける。"""
    headers, body = parse_headers(path.read_text(encoding="utf-8", errors="replace"))
    return headers, body, masker.msisdn(headers.get("msisdn", ""))


def safe_name(path: Path) -> str:
    """ログに書くファイル名。番号などに見える名前は、ハッシュに置き換える。"""
    return path.name if passes(path.name) else "F-" + letter_digest(path.name, 12)


def mask_complaint(path: Path, masker: Masker, vault: Vault | None, vocabulary: set[str], *,
                   parsed: tuple[dict[str, str], str, str | None] | None = None,
                   kyc: dict[str, Any] | None = None) -> Complaint:
    """苦情1件をマスクする。`parsed` と `kyc` は、まとめて取り込むときに先に読んでおいたもの
    (無ければここで読む。そのときは保管庫に1件ぶん問い合わせる)。"""
    headers, body, sub_token = parsed if parsed is not None else read_complaint(path, masker)
    if kyc is None:
        kyc = (vault.get_kyc(sub_token) if vault is not None and sub_token else None) or {}

    def clean(text: str) -> str:
        text = _exact(text, kyc.get("address"), REMOVED)
        text = _exact(text, kyc.get("account_no"), REMOVED)
        text = masker.scrub_text(text, [kyc["name"]] if kyc.get("name") else [])
        # 最後に、外に出す文の検査で残りを伏せる(マスクの規則の取りこぼしを、索引と embedding に入れない)
        return DEFAULT_GUARD.redact(scrub_name_runs(text, vocabulary))

    complaint_id = headers.get("complaint_id", "")
    if not (_ID.fullmatch(complaint_id) and passes(complaint_id)):
        # ID が無い、ID として使えない文字を含む、または番号に見える(10桁以上の数字。平文の番号かもしれず、答えに
        # 書くと外に出す文の検査が止める): ファイル名から作る(ファイル名も平文かもしれないのでハッシュ)
        complaint_id = "F-" + letter_digest(path.name, 12)
    channel = headers.get("channel", "")
    channel = channel if _LABEL.fullmatch(channel) and passes(channel) else "unknown"
    plan = headers.get("plan", "")
    circle = headers.get("circle", "")
    received: date | None = None
    try:
        received = datetime.fromisoformat(headers.get("received_at", "").replace("Z", "+00:00")).date()
    except ValueError:
        pass
    subject = clean(headers.get("subject", ""))[:120]
    title = f"Complaint {complaint_id} ({channel})" + (f": {subject}" if subject else "")
    return Complaint(
        doc_id=f"complaint:{complaint_id}", title=title, body=clean(body).strip(),
        plan=plan if _ID.fullmatch(plan) and passes(plan) else None,
        circle=circle if _ID.fullmatch(circle) and passes(circle) else None,
        doc_date=received, sub_token=sub_token, source_ref=f"complaint {complaint_id}")
