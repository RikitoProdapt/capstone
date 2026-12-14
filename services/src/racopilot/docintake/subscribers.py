"""加入者台帳(`landing/subscribers.csv`)の取り込み(clear zone)。

- MSISDN、IMSI、IMEI、口座番号はトークンにし、対応を保管庫に入れる。
- 氏名、住所、口座番号は保管庫だけに置く(暗号化)。身分証の番号(`id_doc_no`)は読んだ行から捨てる。
- 業務の置き場には、マスク済みの台帳(`subscriber_profile`)だけを書く。
"""
from __future__ import annotations

import csv
import logging
import re
from datetime import date
from pathlib import Path

import psycopg

from ..masking import Masker
from ..vault import Vault

log = logging.getLogger(__name__)
_BATCH = 2000
_SAFE = re.compile(r"[A-Za-z0-9_.\-]{1,40}")


def _safe(value: str | None) -> str | None:
    value = (value or "").strip()
    return value if _SAFE.fullmatch(value) else None


def _date(value: str | None) -> date | None:
    try:
        return date.fromisoformat((value or "").strip()[:10])
    except ValueError:
        return None


def load_subscribers(path: Path, masker: Masker, vault: Vault, pg_dsn: str) -> dict[str, int]:
    """→ {"loaded": 件数, "rejected": 件数}。拒否した行は中身をログに出さない(行番号だけ)。"""
    loaded = rejected = 0
    tokens: list[tuple[str, str, str | None]] = []
    kyc: list[tuple[str, dict]] = []
    profiles: list[tuple] = []

    def flush() -> None:
        if tokens:
            vault.register_many(tokens)
            vault.put_kyc_many(kyc)
            with psycopg.connect(pg_dsn) as conn, conn.cursor() as cur:
                cur.executemany(
                    "INSERT INTO subscriber_profile (sub_token, circle, tariff_id, status, activation_date, "
                    "imsi_token, imei_token, account_token) VALUES (%s, %s, %s, %s, %s, %s, %s, %s) "
                    "ON CONFLICT (sub_token) DO UPDATE SET circle = EXCLUDED.circle, tariff_id = EXCLUDED.tariff_id, "
                    "status = EXCLUDED.status, activation_date = EXCLUDED.activation_date, "
                    "imsi_token = EXCLUDED.imsi_token, imei_token = EXCLUDED.imei_token, "
                    "account_token = EXCLUDED.account_token, updated_at = now()", profiles)
            tokens.clear()
            kyc.clear()
            profiles.clear()

    with path.open(encoding="utf-8", newline="") as f:
        for line_no, row in enumerate(csv.DictReader(f), start=2):
            row.pop("id_doc_no", None)                      # 身分証の番号はここで捨てる
            sub_token = masker.msisdn(row.get("msisdn") or "")
            if sub_token is None:
                rejected += 1
                log.warning("subscribers.csv: row rejected (line %d, reason=bad_msisdn)", line_no)
                continue
            imsi = (row.get("imsi") or "").strip()
            imei = (row.get("imei") or "").strip()
            account = (row.get("account_no") or "").strip()
            imsi_token = masker.imsi(imsi) if imsi else None
            imei_token = masker.imei(imei) if imei else None
            account_token = masker.account(account) if account else None
            tokens.append(("msisdn", row["msisdn"], sub_token))
            if imsi:
                tokens.append(("imsi", imsi, imsi_token))
            if imei:
                tokens.append(("imei", imei, imei_token))
            if account:
                tokens.append(("account", account, account_token))
            kyc.append((sub_token, {"name": (row.get("name") or "").strip(),
                                    "address": (row.get("address") or "").strip(), "account_no": account}))
            circle = _safe(row.get("circle")) or sub_token.split("-")[1]
            profiles.append((sub_token, circle, _safe(row.get("tariff_id")), _safe(row.get("status")),
                             _date(row.get("activation_date")), imsi_token, imei_token, account_token))
            loaded += 1
            if len(profiles) >= _BATCH:
                flush()
    flush()
    return {"loaded": loaded, "rejected": rejected}


def name_vocabulary(path: Path) -> set[str]:
    """台帳にある氏名の語(小文字)。苦情の本文に出てくる、本人以外の氏名を消すのに使う。clear zone の中だけで持つ。"""
    words: set[str] = set()
    if not path.exists():
        return words
    with path.open(encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            words.update(w.lower() for w in re.findall(r"[^\W\d_]{3,}", row.get("name") or ""))
    return words
