from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render

from ledger.models import LedgerEntry, LedgerTransaction

from . import services
from .forms import MoveForm, WalletForm
from .models import Beneficiary, Wallet

ACTIVITY_PER_PAGE = 10


def _wallet_cards(user):
    """Each wallet with its balance and progress, all calculated from the ledger."""
    cards = []
    for wallet in Wallet.objects.filter(user=user):
        balance = services.wallet_balance(wallet)
        cards.append({"wallet": wallet, "balance": balance, "percent": services.target_percent(wallet, balance)})
    return cards


def _activity(request, entries, filters):
    """
    One page of wallet ledger entries, newest first, with the In / Out filter and search.
    `filters` are the labels for all / in / out, e.g. Money in / Money out, or Allocated / Moved.
    """
    entries = entries.select_related("transaction", "account__wallet").order_by("-transaction__created_at", "-pk")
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
    return {
        "page": page,
        "page_range": page.paginator.get_elided_page_range(page.number, on_each_side=2, on_ends=1),
        "activity_filter": activity_filter,
        "activity_filters": filters,
        "search": search,
    }


def _destinations_context(request, tab):
    context = {"tab": tab}
    if tab == "beneficiary":
        context["beneficiaries"] = Beneficiary.objects.filter(user=request.user, archived_at__isnull=True)
    else:
        context["cards"] = _wallet_cards(request.user)
        entries = LedgerEntry.objects.filter(account__wallet__user=request.user)
        context.update(_activity(request, entries, [("all", "All"), ("in", "Money in"), ("out", "Money out")]))
    return context


def _wallet_for(request, pk):
    # Filtering by user means someone else's wallet id gives 404, not a peek at their wallet
    return get_object_or_404(Wallet, pk=pk, user=request.user)


def _wallet_detail_context(request, wallet):
    totals = services.wallet_totals(wallet)
    entries = LedgerEntry.objects.filter(account=wallet.ledger_account)
    context = {
        "wallet": wallet,
        "totals": totals,
        "percent": services.target_percent(wallet, totals["balance"]),
        "can_move": request.user.is_kyc_approved,
    }
    context.update(_activity(request, entries, [("all", "All"), ("in", "Allocated"), ("out", "Moved")]))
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
            request.user, data["name"], data["category"], data["accent_color"], data["target_kobo"], data["description"]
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
    wallet = _wallet_for(request, pk)
    return render(request, "destinations/wallet_detail.html", _wallet_detail_context(request, wallet))


@login_required
def wallet_edit_view(request, pk):
    wallet = _wallet_for(request, pk)
    form = WalletForm(request.POST or None, user=request.user, wallet=wallet)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        services.update_wallet(
            wallet, data["name"], data["category"], data["accent_color"], data["target_kobo"], data["description"]
        )
        messages.success(request, "Wallet updated.")
        return redirect("destinations:wallet_detail", pk=wallet.pk)

    context = _wallet_detail_context(request, wallet)
    context["wallet_form"] = form
    return render(request, "destinations/wallet_detail.html", context)


@login_required
def wallet_move_view(request, pk):
    """
    Move to Salary Account, in two steps (PRD FR-11):
    1. enter the amount;  2. review source, destination, amount and fee, then confirm.
    """
    wallet = _wallet_for(request, pk)
    if not request.user.is_kyc_approved:
        messages.error(request, "Moving money unlocks after identity verification (KYC) is approved.")
        return redirect("destinations:wallet_detail", pk=wallet.pk)

    # A second click on Confirm (or a refresh) finds the move already recorded and changes nothing
    if request.method == "POST" and request.POST.get("action") == "confirm":
        if LedgerTransaction.objects.filter(reference=request.POST.get("reference", "")).exists():
            messages.success(request, "Money moved to your salary account.")
            return redirect("destinations:wallet_detail", pk=wallet.pk)

    available = services.wallet_balance(wallet)
    form = MoveForm(request.POST or None, available_kobo=available)
    step = "amount"
    if request.method == "POST" and form.is_valid():
        amount_kobo = form.cleaned_data["amount"]
        if request.POST.get("action") == "confirm" and form.cleaned_data["reference"]:
            try:
                services.move_to_salary(wallet, amount_kobo, form.cleaned_data["reference"])
            except services.MoveError as error:
                messages.error(request, str(error))
            else:
                messages.success(request, "Money moved to your salary account.")
            return redirect("destinations:wallet_detail", pk=wallet.pk)
        # Review step: fix the reference now, so confirming twice moves the money once
        step = "review"
        form = MoveForm(
            {"amount": request.POST["amount"], "reference": services.new_move_reference()}, available_kobo=available
        )
        form.is_valid()

    context = _wallet_detail_context(request, wallet)
    context.update(
        {
            "move_form": form,
            "move_step": step,
            "available": available,
            "balance_after": available - form.cleaned_data["amount"] if step == "review" else None,
        }
    )
    return render(request, "destinations/wallet_detail.html", context)
