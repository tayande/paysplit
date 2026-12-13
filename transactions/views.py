import csv
from datetime import date

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.http import Http404, HttpResponse
from django.shortcuts import render
from django.utils import timezone

from destinations.models import Beneficiary, Wallet
from payments.models import SalaryAccount

from . import pdf, services

PER_PAGE = 10
STATUS_FILTERS = [("all", "All"), ("success", "Success"), ("pending", "Pending"), ("failed", "Failed")]


def _parse_date(text):
    try:
        return date.fromisoformat(text)
    except (TypeError, ValueError):
        return None


def _filters(request):
    """The filters from the address bar, cleaned: unknown values fall back to "all"."""
    status = request.GET.get("status", "all")
    direction = request.GET.get("direction", "all")
    return {
        "status": status if status in dict(STATUS_FILTERS) else "all",
        "direction": direction if direction in ("in", "out") else "all",
        "start": _parse_date(request.GET.get("from")),
        "end": _parse_date(request.GET.get("to")),
        "search": request.GET.get("q", "").strip(),
    }


def _extra_filters(request):
    """
    Type and destination filters (PRD FR-22). The destination is "wallet-<id>" or "beneficiary-<id>",
    looked up among the signed-in user's own wallets and beneficiaries only.
    """
    type_key = request.GET.get("type", "all")
    type_key = type_key if type_key in dict(services.TYPE_FILTERS) else "all"
    wallet = beneficiary = None
    destination = request.GET.get("destination", "")
    kind, _, pk = destination.partition("-")
    if pk.isdigit():
        if kind == "wallet":
            wallet = Wallet.objects.filter(user=request.user, pk=pk).first()
        elif kind == "beneficiary":
            beneficiary = Beneficiary.objects.filter(user=request.user, pk=pk).first()
    if wallet is None and beneficiary is None:
        destination = ""
    return {"type": type_key, "destination": destination, "wallet": wallet, "beneficiary": beneficiary}


def _filtered_entries(request):
    """The user's transactions with every filter on the page applied (the list and the CSV use this)."""
    filters, extra = _filters(request), _extra_filters(request)
    entries = services.filter_entries(services.entries_for(request.user), request.user, **filters)
    entries = services.filter_type(entries, request.user, extra["type"])
    entries = services.filter_destination(entries, request.user, wallet=extra["wallet"], beneficiary=extra["beneficiary"])
    return entries, filters, extra


@login_required
def transactions_view(request):
    entries, filters, extra = _filtered_entries(request)
    page = Paginator(entries, PER_PAGE).get_page(request.GET.get("page"))
    return render(request, "transactions/list.html", {
        "rows": services.describe(page.object_list, request.user),
        "page": page,
        "page_range": page.paginator.get_elided_page_range(page.number, on_each_side=2, on_ends=1),
        "filters": filters,
        "extra": extra,
        "status_filters": STATUS_FILTERS,
        "type_filters": services.TYPE_FILTERS,
        "destination_groups": [
            ("Wallets", [(f"wallet-{w.pk}", w.name) for w in Wallet.objects.filter(user=request.user)]),
            ("Beneficiaries", [(f"beneficiary-{b.pk}", b.name) for b in Beneficiary.objects.filter(user=request.user)]),
        ],
    })


@login_required
def receipt_view(request, reference):
    """A receipt for one transaction. Only the user's own: the lookup is inside their salary account."""
    return render(request, "transactions/receipt.html", {"row": _receipt_row(request, reference), "sandbox": settings.PAYMENTS_SANDBOX})


def _receipt_row(request, reference):
    """One of the user's own transactions (the lookup is inside their salary account), or a 404."""
    entries = services.entries_for(request.user).filter(transaction__reference=reference)
    rows = services.describe(entries, request.user)
    if not rows:
        raise Http404
    return max(rows, key=lambda r: r["amount_kobo"])  # a salary with a fee has two lines: show the salary


@login_required
def receipt_pdf_view(request, reference):
    """The receipt as a PDF file (PRD FR-23: users can download receipts)."""
    row = _receipt_row(request, reference)
    response = HttpResponse(pdf.receipt_pdf(request.user, row, settings.PAYMENTS_SANDBOX), content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="paysplit-receipt-{reference}.pdf"'
    return response


@login_required
def statement_pdf_view(request):
    """
    PDF account statement for the chosen period (PRD FR-22, FR-23). It covers every transaction of the
    salary account in the period, so the opening and closing balances reconcile with the lines listed.
    """
    filters = _filters(request)
    summary = services.statement_summary(request.user, filters["start"], filters["end"])
    rows = services.describe(summary["entries"], request.user)
    account = SalaryAccount.objects.filter(user=request.user).first()
    document = pdf.statement_pdf(request.user, account, summary, rows, filters["start"], filters["end"], settings.PAYMENTS_SANDBOX)
    response = HttpResponse(document, content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="paysplit-statement-{timezone.localdate():%Y-%m-%d}.pdf"'
    response["Cache-Control"] = "no-store"
    return response


def _safe_cell(value):
    """
    Spreadsheet apps run a cell starting with = + - @ as a formula (CSV injection). Names typed by users
    (e.g. a beneficiary called "=HYPERLINK(...)") are prefixed with ' so they show as plain text.
    """
    text = str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@") else text


@login_required
def statement_csv_view(request):
    """CSV statement of the filtered transactions (all pages), for Excel or Google Sheets."""
    entries, _, _ = _filtered_entries(request)
    response = HttpResponse(content_type="text/csv")
    response["Content-Disposition"] = f'attachment; filename="paysplit-statement-{timezone.localdate():%Y-%m-%d}.csv"'
    writer = csv.writer(response)
    writer.writerow(["Date", "Reference", "Type", "Description", "From", "To", "Status", "Money in (NGN)", "Money out (NGN)"])
    for row in services.describe(entries, request.user):
        naira, kobo = divmod(abs(row["amount_kobo"]), 100)
        naira = f"{naira}.{kobo:02d}"  # whole-number arithmetic, never float
        writer.writerow([
            timezone.localtime(row["date"]).strftime("%Y-%m-%d %H:%M"),
            row["reference"],
            row["kind"],
            _safe_cell(row["description"]),
            _safe_cell(row["source"]),
            _safe_cell(row["destination"]),
            row["status_label"],
            naira if row["amount_kobo"] > 0 else "",
            naira if row["amount_kobo"] < 0 else "",
        ])
    return response
