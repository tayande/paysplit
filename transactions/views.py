import csv
from datetime import date

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.http import Http404, HttpResponse
from django.shortcuts import render
from django.utils import timezone

from . import services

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


@login_required
def transactions_view(request):
    filters = _filters(request)
    entries = services.filter_entries(services.entries_for(request.user), request.user, **filters)
    page = Paginator(entries, PER_PAGE).get_page(request.GET.get("page"))
    return render(request, "transactions/list.html", {
        "rows": services.describe(page.object_list, request.user),
        "page": page,
        "page_range": page.paginator.get_elided_page_range(page.number, on_each_side=2, on_ends=1),
        "filters": filters,
        "status_filters": STATUS_FILTERS,
    })


@login_required
def receipt_view(request, reference):
    """A receipt for one transaction. Only the user's own: the lookup is inside their salary account."""
    entries = services.entries_for(request.user).filter(transaction__reference=reference)
    rows = services.describe(entries, request.user)
    if not rows:
        raise Http404
    return render(request, "transactions/receipt.html", {"row": rows[0], "sandbox": settings.PAYMENTS_SANDBOX})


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
    filters = _filters(request)
    entries = services.filter_entries(services.entries_for(request.user), request.user, **filters)
    response = HttpResponse(content_type="text/csv")
    response["Content-Disposition"] = f'attachment; filename="paysplit-statement-{timezone.localdate():%Y-%m-%d}.csv"'
    writer = csv.writer(response)
    writer.writerow(["Date", "Reference", "Type", "Description", "Status", "Money in (NGN)", "Money out (NGN)"])
    for row in services.describe(entries, request.user):
        naira, kobo = divmod(abs(row["amount_kobo"]), 100)
        naira = f"{naira}.{kobo:02d}"  # whole-number arithmetic, never float
        writer.writerow([
            timezone.localtime(row["date"]).strftime("%Y-%m-%d %H:%M"),
            row["reference"],
            row["kind"],
            _safe_cell(row["description"]),
            row["status_label"],
            naira if row["amount_kobo"] > 0 else "",
            naira if row["amount_kobo"] < 0 else "",
        ])
    return response
