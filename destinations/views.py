from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render

from ledger.models import LedgerEntry

from . import services
from .forms import WalletForm
from .models import Beneficiary, Wallet

ACTIVITY_PER_PAGE = 10
ACTIVITY_FILTERS = [("all", "All"), ("in", "Money in"), ("out", "Money out")]


def _wallet_cards(user):
    """Each wallet with its balance and progress, all calculated from the ledger."""
    cards = []
    for wallet in Wallet.objects.filter(user=user):
        balance = services.wallet_balance(wallet)
        cards.append({"wallet": wallet, "balance": balance, "percent": services.target_percent(wallet, balance)})
    return cards


def _wallet_activity(request):
    """Ledger entries on the user's wallets, newest first, with the All / Money in / Money out filter and search."""
    entries = (
        LedgerEntry.objects.filter(account__wallet__user=request.user)
        .select_related("transaction", "account__wallet")
        .order_by("-transaction__created_at", "-pk")
    )
    activity_filter = request.GET.get("activity", "all")
    if activity_filter == "in":
        entries = entries.filter(amount_kobo__gt=0)
    elif activity_filter == "out":
        entries = entries.filter(amount_kobo__lt=0)
    else:
        activity_filter = "all"

    search = request.GET.get("q", "").strip()
    if search:
        entries = entries.filter(
            Q(transaction__reference__icontains=search) | Q(account__wallet__name__icontains=search)
        )

    page = Paginator(entries, ACTIVITY_PER_PAGE).get_page(request.GET.get("page"))
    page_range = page.paginator.get_elided_page_range(page.number, on_each_side=2, on_ends=1)
    return {"page": page, "page_range": page_range, "activity_filter": activity_filter, "search": search}


def _destinations_context(request, tab):
    context = {"tab": tab, "activity_filters": ACTIVITY_FILTERS}
    if tab == "beneficiary":
        context["beneficiaries"] = Beneficiary.objects.filter(user=request.user, archived_at__isnull=True)
    else:
        context["cards"] = _wallet_cards(request.user)
        context.update(_wallet_activity(request))
    return context


@login_required
def destinations_view(request):
    tab = "beneficiary" if request.GET.get("tab") == "beneficiary" else "wallets"
    return render(request, "destinations/destinations.html", _destinations_context(request, tab))


@login_required
def wallet_create_view(request):
    form = WalletForm(request.POST or None, user=request.user)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        wallet = services.create_wallet(
            request.user, data["name"], data["category"], data["accent_color"], data["target_kobo"]
        )
        if request.POST.get("action") == "create_rule":
            # Split rules are not built yet, so Create Rule saves the wallet and returns here for now
            messages.success(request, f"{wallet.name} created. You can link it to a split rule once rules are available.")
        else:
            messages.success(request, f"{wallet.name} created.")
        return redirect("destinations:list")

    context = _destinations_context(request, "wallets")
    context["wallet_form"] = form
    return render(request, "destinations/destinations.html", context)


@login_required
def wallet_detail_view(request, pk):
    # Filtering by user means someone else's wallet id gives 404, not a peek at their wallet
    wallet = get_object_or_404(Wallet, pk=pk, user=request.user)
    totals = services.wallet_totals(wallet)
    return render(
        request,
        "destinations/wallet_detail.html",
        {"wallet": wallet, "totals": totals, "percent": services.target_percent(wallet, totals["balance"])},
    )
