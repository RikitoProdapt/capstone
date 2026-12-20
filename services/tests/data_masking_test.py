"""マスクの試験。docs/reference/contracts.md 3章の表の値と、自由文の掃除。"""
from __future__ import annotations

import pytest

from racopilot.masking import Masker

KEY = b"test-key-not-for-production"


@pytest.fixture
def masker() -> Masker:
    return Masker(KEY, {"9820": "CIRCLE07"}, {"MH-MUM-04512": ("C-118", "CIRCLE07")})


def test_contract_vectors(masker: Masker):
    assert masker.h("msisdn", "9820012345") == "I4LO4P5GFFQE"
    assert masker.msisdn("+91 98200 12345", "CIRCLE07") == "98XX-CIRCLE07-SUB_I4LO4P5GFFQE"
    assert masker.msisdn("+91 98200 12345") == "98XX-CIRCLE07-SUB_I4LO4P5GFFQE"   # 番号帯の表から
    assert masker.imsi("404200123456789") == "IMSI_RPLK5R3BBULH"
    assert masker.cell("MH-MUM-04512") == "CELL_7JQENLK6T53B"
    assert masker.host("med-gw-01.blr.opnet.example") == "NE_ORGYTPFI2TTR"
    assert masker.host("MED-GW-01.blr.opnet.example") == "NE_ORGYTPFI2TTR"
    assert masker.ipv4("10.12.3.4") == "NET_2BDR2ZW4.XAY2"
    assert masker.ipv4("10.12.3.99") == "NET_2BDR2ZW4.4NMI"


def test_msisdn_normalisation(masker: Masker):
    token = "98XX-CIRCLE07-SUB_I4LO4P5GFFQE"
    for raw in ("9820012345", "09820012345", "919820012345", "+91-98200-12345", "(+91) 98200 12345"):
        assert masker.msisdn(raw) == token
    assert masker.msisdn("12345") is None
    assert masker.msisdn("7000012345") == "70XX-CIRCLE00-SUB_" + masker.h("msisdn", "7000012345")
    assert masker.cell_cluster("MH-MUM-04512") == "C-118"
    assert masker.cell_cluster("unknown") == "C-000"


def test_from_files(tmp_path):
    (tmp_path / "number_series.csv").write_text("prefix4,circle\n9820,CIRCLE07\n", encoding="utf-8")
    (tmp_path / "cells.csv").write_text("cell_id,lat,lon,cell_cluster,circle\nMH-MUM-04512,19.07,72.87,C-118,CIRCLE07\n",
                                        encoding="utf-8")
    m = Masker.from_files(KEY, tmp_path)
    assert m.msisdn("9820012345") == "98XX-CIRCLE07-SUB_I4LO4P5GFFQE"
    assert m.cell_cluster("MH-MUM-04512") == "C-118"


SUB = "98XX-CIRCLE07-SUB_I4LO4P5GFFQE"


@pytest.mark.parametrize("text,expected", [
    ("call me on 9820012345 please", f"call me on {SUB} please"),
    ("my number +91 98200 12345.", f"my number {SUB}."),
    ("my number is 098200-12345, thanks", f"my number is {SUB}, thanks"),
    ("number９８２００１２３４５", f"number{SUB}"),                       # 全角の数字、前に空白なし
    ("Aadhaar 1234 5678 9012 attached", "Aadhaar [REMOVED] attached"),
    ("Aadhaar 919820012345", "Aadhaar [REMOVED]"),                        # + のない12桁は消す
    ("PAN ABCDE1234F here", "PAN [REMOVED] here"),
    ("card 4111 1111 1111 1111", "card [REMOVED]"),
    ("imsi 404200123456789", "imsi IMSI_RPLK5R3BBULH"),
    ("imei 356938035643809", "imei [REMOVED]"),
    ("mail a.b+c@example.co.in now", "mail [REMOVED] now"),
    ("from med-gw-01.blr.opnet.example (10.12.3.4)", "from NE_ORGYTPFI2TTR (NET_2BDR2ZW4.XAY2)"),
    ("ip 999.1.1.1", "ip [REMOVED]"),
    ("api_key=abc123 password: \"p w\" secret=xyz; token=t0k", "api_key=[REMOVED] password: [REMOVED] secret=[REMOVED]; token=[REMOVED]"),
    ("Authorization: Bearer eyJhbGciOi.xyz", "Authorization: Bearer [REMOVED]"),
    ("access_token=abc.def", "access_token=[REMOVED]"),
    ("sub_token=98XX-CIRCLE07-SUB_ABCDEFGH2345 ok", "sub_token=98XX-CIRCLE07-SUB_ABCDEFGH2345 ok"),
    ("on 2026-12-11 10:20:30 and 2026-12-11T10:20:30Z I paid 199.00 for 2 GB", "on 2026-12-11 10:20:30 and 2026-12-11T10:20:30Z I paid 199.00 for 2 GB"),
    ("2026-12-11 9820012345", f"2026-12-11 {SUB}"),
    ("file USG_medgw01_20261211_000123.csv seq 123", "file USG_medgw01_20261211_000123.csv seq 123"),
    # 位置(座標と平文のセル ID)、身分証の番号、名前の付いた秘密、デーヴァナーガリーの数字
    ("my tower MH-MUM-04512 near 19.07601, 72.87765", "my tower CELL_7JQENLK6T53B near [REMOVED]"),
    ("lat=19.07601 lon=72.87765", "lat=[REMOVED] lon=[REMOVED]"),
    ("My voter ID is ABC1234567. passport K1234567, licence no: MH0220110012345",
     "My voter ID is [REMOVED]. passport [REMOVED], licence no: [REMOVED]"),
    ("client_secret=abc123 db_password: x credential: y", "client_secret=[REMOVED] db_password: [REMOVED] credential: [REMOVED]"),
    ("Authorization: Basic dXNlcjpwYXNz and Bearer eyJhbGciOiJIUzI1NiJ9abc", "Authorization: Basic [REMOVED] and Bearer [REMOVED]"),
    ("key sk-proj-abcdefghijklmnop1234", "key [REMOVED]"),
    ("call ९८२००१२३४५ please", f"call {SUB} please"),
    ("the epic plan PP199 v3.2, 5 tokens", "the epic plan PP199 v3.2, 5 tokens"),
    ("98200.12345 or (982) 001-2345", f"{SUB} or {SUB}"),
    ("pan abcde1234f, key sk_abcdefghijklmnopqrstuvwx", "pan [REMOVED], key [REMOVED]"),
    ("tok eyJ" + "hbGciOiJIUzI1.eyJzdWIiOiIxMjM0.abcdefghijk ftp://u:" + "p4ss@host/x",   # 試験用の偽の値
     "tok [REMOVED] ftp://u:" + "[REMOVED]@host/x"),
])
def test_scrub_text(masker: Masker, text: str, expected: str):
    assert masker.scrub_text(text) == expected


def test_scrub_delhi_cell_is_a_cell_not_an_id_document(masker: Masker):
    # DL はデリーの circle の略号。運転免許の番号として消さず、セル ID としてトークンにする
    assert masker.scrub_text("tower DL-DEL-21588 down") == f"tower {masker.cell('DL-DEL-21588')} down"


def test_scrub_bearer_keeps_scheme_out(masker: Masker):
    out = masker.scrub_text("Authorization: Bearer abc.def.ghi next")
    assert "abc.def.ghi" not in out and out.endswith(" next")


def test_scrub_names(masker: Masker):
    text = "I, Rahul  Sharma, was overcharged. Regards, RAHUL. Mr. Sharma's phone 9820012345. Sharmaji is someone else."
    out = masker.scrub_text(text, ["Rahul Sharma"])
    assert "Rahul" not in out and "RAHUL" not in out and "Sharma's" not in out
    assert out.count("[NAME]") == 3
    assert "Sharmaji" in out            # 語の途中は置き換えない
    assert SUB in out


def test_scrub_is_idempotent(masker: Masker):
    text = "9820012345 at med-gw-01.blr.opnet.example 10.12.3.4 a@b.io"
    once = masker.scrub_text(text)
    assert masker.scrub_text(once) == once
