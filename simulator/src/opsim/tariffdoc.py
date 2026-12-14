"""タリフ文書(PDF)。1ファイルが1つの版。料金表と、番号つきの条項を持つ。

文字は標準フォントで置くので、pypdf でそのまま取り出せる。
"""

from __future__ import annotations

from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from .common import RATING_GROUPS, money
from .world import Tariff

_UNIT_WORD = {"sec": "second", "count": "message", "KB": "KB"}


def clauses(t: Tariff) -> list[tuple[str, str]]:
    """条項。番号と本文。料金の計算、zero-rating、ローミング、返金の決まりを含む。"""
    zr = t.zero_rated
    data_us, data_p = t.rates["default"]
    out = [
        ("1.1", f"This document is the published tariff for prepaid plan {t.tariff_id} ({t.name}), document version "
                f"{t.doc_version}, effective from {t.effective_from}. It replaces all earlier versions of this plan."),
        ("1.2", f"The plan is offered in the following service areas: {', '.join(t.circles)}."),
        ("2.1", f"The pack price is Rs {money(t.pack_price)} and the pack is valid for {t.validity_days} days from "
                "the time of a successful recharge."),
        ("2.2", "Usage is charged against the prepaid main balance at the rates in the rate table of this document."),
        ("3.1", "The charge for each usage event is calculated as: the quantity divided by the unit size, rounded up "
                "to the next whole unit, multiplied by the price per unit."),
        ("3.2", "Voice calls are measured in seconds, SMS in messages and data sessions in kilobytes (KB). "
                "A partial unit is charged as a full unit."),
    ]
    if zr:
        out += [
            ("4.1", f"Zero-rated rating groups on this plan: {', '.join(zr)}. Usage classified under these rating "
                    "groups is charged at Rs 0.00 and is not deducted from the main balance."),
            ("4.2", "Zero-rating applies only to traffic of the listed applications used on the handset. Tethering, "
                    "proxy, VPN or tunnelled traffic is excluded and is charged under the default data rating group."),
            ("4.3", "Zero-rated usage above 2 GB per day per subscriber is subject to review under the fair usage "
                    "policy and may be re-rated at the default data rate."),
        ]
        others = [g for g in ("zr-social", "zr-edu") if g not in zr]
        if others:
            out.append(("4.4", f"The rating group {', '.join(others)} is not zero-rated on this plan and is charged "
                               f"at Rs {money(data_p)} per {data_us} KB."))
    else:
        out += [
            ("4.1", "This plan has no zero-rated rating groups. Usage under zr-social and zr-edu is charged at the "
                    f"rate shown in the rate table (Rs {money(data_p)} per {data_us} KB)."),
            ("4.2", "A charge of Rs 0.00 for data usage on this plan is not a valid rating outcome."),
        ]
    rv_us, rv_p = t.rates["roam-voice"]
    rd_us, rd_p = t.rates["roam-data"]
    out += [
        ("5.1", f"While roaming on a partner network, voice is charged at Rs {money(rv_p)} per {rv_us} seconds, data at "
                f"Rs {money(rd_p)} per {rd_us} KB and SMS at Rs {money(t.rates['roam-sms'][1])} per message."),
        ("5.2", "Roaming usage is rated when the partner network reports it. Roaming usage is never zero-rated."),
        ("6.1", "A recharge is added to the main balance in full. The balance after a recharge equals the balance "
                "before the recharge plus the recharge amount."),
        ("6.2", "If the same usage event is charged more than once, or is charged at a rate different from this "
                "document, the excess is credited back to the main balance after verification."),
        ("7.1", "Complaints about charges may be raised within 45 days of the usage through customer care, the "
                "self-care app or a retail outlet. The operator answers within 7 working days."),
    ]
    return out


def write_tariff_pdf(t: Tariff, path: Path) -> None:
    styles = getSampleStyleSheet()
    body = styles["BodyText"]
    doc = SimpleDocTemplate(
        str(path), pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm, topMargin=18 * mm, bottomMargin=18 * mm,
        title=f"{t.tariff_id} {t.name}", author="Operator Tariff Office", invariant=1,
    )
    story = [
        Paragraph(f"Prepaid Tariff Document: {t.name}", styles["Title"]),
        Paragraph(f"Tariff ID: {t.tariff_id}", body),
        Paragraph(f"Document version: {t.doc_version}", body),
        Paragraph(f"Effective from: {t.effective_from}", body),
        Paragraph(f"Pack price: Rs {money(t.pack_price)}", body),
        Paragraph(f"Validity: {t.validity_days} days", body),
        Paragraph(f"Service areas: {', '.join(t.circles)}", body),
        Paragraph(f"Zero-rated rating groups: {', '.join(t.zero_rated) if t.zero_rated else 'none'}", body),
        Spacer(1, 6 * mm),
        Paragraph("Rate table", styles["Heading2"]),
    ]
    rows = [["Service", "Rating group", "Unit", "Unit size", "Price per unit (Rs)"]]
    for rg, (unit_size, price) in t.rates.items():
        rows.append([RATING_GROUPS[rg][0], rg, RATING_GROUPS[rg][1], str(unit_size), money(price)])
    table = Table(rows, colWidths=[30 * mm, 35 * mm, 25 * mm, 25 * mm, 40 * mm])
    table.setStyle(
        TableStyle(
            [
                ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
                ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("ALIGN", (3, 1), (-1, -1), "RIGHT"),
            ]
        )
    )
    story += [table, Spacer(1, 6 * mm), Paragraph("Terms and conditions", styles["Heading2"])]
    titles = {
        "1": "Scope", "2": "Pack and balance", "3": "Charging and rounding", "4": "Zero-rated services",
        "5": "Roaming", "6": "Recharges and corrections", "7": "Complaints",
    }
    seen = set()
    for cid, text in clauses(t):
        head = cid.split(".")[0]
        if head not in seen:
            seen.add(head)
            story.append(Paragraph(f"{head}. {titles[head]}", styles["Heading3"]))
        story.append(Paragraph(f"{cid} {text}", body))
    doc.build(story)
