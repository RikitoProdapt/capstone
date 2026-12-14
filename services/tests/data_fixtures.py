"""試験用の入力を作る。タリフ PDF は docintake/TARIFF_LAYOUT.md の決まりどおりに reportlab で書く。"""
from __future__ import annotations

from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

DEFAULT_RATES = [
    ("voice", "local", "second", 60, "0.50"),
    ("voice", "std", "second", 60, "0.75"),
    ("sms", "sms", "event", 1, "0.10"),
    ("data", "default", "KB", 1024, "0.25"),
    ("data", "zr-social", "KB", 1024, "0.25"),
    ("roaming", "roam-data", "KB", 10, "0.05"),
]
DEFAULT_CLAUSES = [
    "Local and STD voice calls are charged per pulse of 60 seconds. A part of a pulse is charged as a full pulse.",
    "Data usage in the zero-rated groups listed above is not charged within the fair usage limit of 2 GB per day.",
    "While roaming, data is charged per 10 KB at the rate above. Customer care is reachable on 1800 123 4567 890.",
    "The pack is valid for 28 days from the date of recharge. Unused benefits lapse at the end of validity.",
]


def write_tariff_pdf(path: Path, *, tariff_id="PP199", name="Smart Pack 199", version=2,
                     effective_from="2026-12-01T00:00:00Z", circles=("CIRCLE07", "CIRCLE11"), pack_price="199.00",
                     rates=DEFAULT_RATES, zero_rated=("zr-social",), clauses=DEFAULT_CLAUSES,
                     clauses_on_new_page=True, as_table_header=False) -> Path:
    styles = getSampleStyleSheet()
    body = styles["BodyText"]
    story = [Paragraph("Prepaid Tariff Document", styles["Title"])]
    header = [("Tariff ID", tariff_id), ("Name", name), ("Version", str(version)),
              ("Effective From", effective_from), ("Circles", ", ".join(circles)), ("Pack Price", pack_price)]
    if as_table_header:
        story.append(Table([[k, v] for k, v in header]))
    else:
        story += [Paragraph(f"{k}: {v}", body) for k, v in header]
    story.append(Spacer(1, 12))
    story.append(Paragraph("Rates", styles["Heading2"]))
    table = Table([["Service", "Rating Group", "Unit", "Unit Size", "Price Per Unit"]] + [list(map(str, r)) for r in rates])
    table.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.grey)]))
    story.append(table)
    story.append(Spacer(1, 12))
    story.append(Paragraph("Zero-rated groups: " + (", ".join(zero_rated) if zero_rated else "none"), body))
    if clauses_on_new_page:
        story.append(PageBreak())
    story.append(Paragraph("Terms and Conditions", styles["Heading2"]))
    story += [Paragraph(f"{i}. {text}", body) for i, text in enumerate(clauses, start=1)]
    SimpleDocTemplate(str(path), pagesize=A4).build(story)
    return path
