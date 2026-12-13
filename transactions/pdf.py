"""
PDF receipts and statements (PRD FR-23, scope "Receipts & statements: CSV / PDF").

Built on the server with ReportLab, a pure-Python PDF library, from the same rows as the web pages,
so a PDF always matches the screen. Amounts are written as "NGN 10,000.00" because the standard PDF
fonts have no naira sign.
"""
from io import BytesIO

from django.utils import timezone
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

BLUE = colors.HexColor("#0B6FB0")
GREY = colors.HexColor("#646B80")
LINE = colors.HexColor("#E4E7EC")


def ngn(kobo):
    """10000000 kobo -> "NGN 100,000.00" (whole-number arithmetic, never float)."""
    sign = "-" if kobo < 0 else ""
    naira, rest = divmod(abs(kobo), 100)
    return f"{sign}NGN {naira:,}.{rest:02d}"


def _styles():
    styles = getSampleStyleSheet()
    return {
        "title": ParagraphStyle("title", parent=styles["Title"], fontSize=18, textColor=colors.black, alignment=0, spaceAfter=2),
        "brand": ParagraphStyle("brand", parent=styles["Normal"], fontSize=11, textColor=BLUE, fontName="Helvetica-Bold"),
        "small": ParagraphStyle("small", parent=styles["Normal"], fontSize=8.5, textColor=GREY, leading=11),
        "cell": ParagraphStyle("cell", parent=styles["Normal"], fontSize=8.5, leading=10.5),
        "amount": ParagraphStyle("amount", parent=styles["Normal"], fontSize=8.5, leading=10.5, alignment=2),
        "body": ParagraphStyle("body", parent=styles["Normal"], fontSize=10, leading=13),
    }


def _when(value):
    return timezone.localtime(value).strftime("%d %b %Y, %I:%M %p")


def _document(buffer, title):
    return SimpleDocTemplate(buffer, pagesize=A4, title=title, author="PaySplit",
                             leftMargin=16 * mm, rightMargin=16 * mm, topMargin=16 * mm, bottomMargin=16 * mm)


def _footer(canvas, doc):
    canvas.saveState()
    canvas.setFont("Helvetica", 7.5)
    canvas.setFillColor(GREY)
    canvas.drawString(16 * mm, 9 * mm, f"PaySplit · generated {timezone.localtime():%d %b %Y %H:%M} · page {doc.page}")
    canvas.restoreState()


def receipt_pdf(user, row, sandbox=False):
    """One transaction's receipt (FR-23): reference, amount, date, source, destination, status and more."""
    buffer, s = BytesIO(), _styles()
    item = row["item"]
    details = [
        ("Reference", row["reference"]),
        ("Type", row["kind"]),
        ("Status", row["status_label"]),
        ("Amount", ngn(abs(row["amount_kobo"]))),
        ("Date and time", _when(row["date"])),
        ("From", row["source"] or "-"),
        ("To", row["destination"] or "-"),
        ("Description", row["description"]),
    ]
    if row["provider_reference"]:
        details.append(("Payment provider reference", row["provider_reference"]))
    if row["fee_kobo"] is not None:
        details.append(("Fee", ngn(row["fee_kobo"])))
    if item and item.rule_id:
        details.append(("Split rule", item.rule.name))
    if item:
        details.append(("Split", f"{item.execution.get_trigger_display()} split of {_when(item.execution.created_at)}"))
    if item and item.reason:
        details.append(("Note", item.reason))
    details.append(("Account holder", user.get_full_name()))

    table = Table([[Paragraph(k, s["small"]), Paragraph(str(v), s["body"])] for k, v in details], colWidths=[52 * mm, 118 * mm])
    table.setStyle(TableStyle([("LINEBELOW", (0, 0), (-1, -1), 0.5, LINE), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                               ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]))
    story = [Paragraph("PaySplit", s["brand"]), Paragraph("Transaction receipt", s["title"]), Spacer(1, 4 * mm), table]
    if sandbox:
        story += [Spacer(1, 6 * mm), Paragraph("Sandbox (test mode): no real money moved.", s["small"])]
    _document(buffer, f"Receipt {row['reference']}").build(story, onFirstPage=_footer, onLaterPages=_footer)
    return buffer.getvalue()


def statement_pdf(user, account, summary, rows, start=None, end=None, sandbox=False):
    """
    An account statement for a period (FR-22, FR-23): the holder and account, opening and closing balance,
    money in and out, and every transaction. Closing = opening + in - out, so the totals reconcile.
    """
    buffer, s = BytesIO(), _styles()
    period = f"{start:%d %b %Y} to {end:%d %b %Y}" if start and end else (
        f"From {start:%d %b %Y}" if start else (f"Up to {end:%d %b %Y}" if end else "All transactions"))
    account_text = (f"{account.bank_name} {account.account_number}" if account and account.account_number else "Not open yet")
    header = Table([
        [Paragraph("Account holder", s["small"]), Paragraph(user.get_full_name(), s["body"]),
         Paragraph("Period", s["small"]), Paragraph(period, s["body"])],
        [Paragraph("Salary account", s["small"]), Paragraph(account_text, s["body"]),
         Paragraph("Generated", s["small"]), Paragraph(_when(timezone.now()), s["body"])],
    ], colWidths=[28 * mm, 57 * mm, 24 * mm, 61 * mm])
    totals = Table([
        ["Opening balance", "Money in", "Money out", "Closing balance"],
        [ngn(summary["opening"]), ngn(summary["money_in"]), ngn(summary["money_out"]), ngn(summary["closing"])],
    ], colWidths=[42.5 * mm] * 4)
    totals.setStyle(TableStyle([("FONTSIZE", (0, 0), (-1, 0), 8), ("TEXTCOLOR", (0, 0), (-1, 0), GREY),
                                ("FONTNAME", (0, 1), (-1, 1), "Helvetica-Bold"), ("BOX", (0, 0), (-1, -1), 0.5, LINE),
                                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#F7F9FC")),
                                ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5)]))
    lines = [["Date", "Reference", "Type", "From / To", "Status", "In (NGN)", "Out (NGN)"]]
    for row in sorted(rows, key=lambda r: r["date"]):  # oldest first, like a bank statement
        other = row["source"] if row["amount_kobo"] > 0 else row["destination"]
        lines.append([
            Paragraph(timezone.localtime(row["date"]).strftime("%d %b %Y<br/>%H:%M"), s["cell"]),
            Paragraph(row["reference"], s["cell"]), Paragraph(row["kind"], s["cell"]), Paragraph(other or "-", s["cell"]),
            Paragraph(row["status_label"], s["cell"]),
            Paragraph(ngn(row["amount_kobo"])[4:] if row["amount_kobo"] > 0 else "", s["amount"]),
            Paragraph(ngn(-row["amount_kobo"])[4:] if row["amount_kobo"] < 0 else "", s["amount"]),
        ])
    if len(lines) == 1:
        lines.append(["", "", Paragraph("No transactions in this period.", s["cell"]), "", "", "", ""])
    listing = Table(lines, colWidths=[22 * mm, 30 * mm, 22 * mm, 35 * mm, 17 * mm, 22 * mm, 22 * mm], repeatRows=1)
    listing.setStyle(TableStyle([("FONTSIZE", (0, 0), (-1, 0), 8), ("TEXTCOLOR", (0, 0), (-1, 0), GREY),
                                 ("LINEBELOW", (0, 0), (-1, -1), 0.4, LINE), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                                 ("ALIGN", (5, 0), (6, 0), "RIGHT")]))
    story = [Paragraph("PaySplit", s["brand"]), Paragraph("Account statement", s["title"]), Spacer(1, 3 * mm), header,
             Spacer(1, 5 * mm), totals, Spacer(1, 6 * mm), listing, Spacer(1, 5 * mm),
             Paragraph("Closing balance = opening balance + money in - money out. Amounts in Nigerian naira (NGN).", s["small"])]
    if sandbox:
        story.append(Paragraph("Sandbox (test mode): no real money moved.", s["small"]))
    _document(buffer, "PaySplit statement").build(story, onFirstPage=_footer, onLaterPages=_footer)
    return buffer.getvalue()
