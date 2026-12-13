import re

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET

from ledger.models import LedgerEntry, LedgerTransaction
from payments import get_provider
from payments.provider import AccountNotFound, ProviderError
from splits.models import SplitItem

from . import services
from .forms import BeneficiaryEditForm, BeneficiaryForm, MoveForm, WalletForm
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


def _beneficiary_list(request):
    """Saved (not removed) beneficiaries, with search and the All / Active / Paused filter."""
    beneficiaries = (
        Beneficiary.objects.filter(user=request.user, archived_at__isnull=True).prefetch_related("split_rules").order_by("name")
    )
    search = request.GET.get("q", "").strip()
    if search:
        beneficiaries = beneficiaries.filter(
            Q(name__icontains=search) | Q(bank_name__icontains=search) | Q(account_name__icontains=search)
        )
    rule_filter = request.GET.get("rule", "all")
    if rule_filter in ("active", "paused"):
        # Active and Paused describe the beneficiary's split rule
        beneficiaries = beneficiaries.filter(split_rules__status=rule_filter)
    else:
        rule_filter = "all"
    page = Paginator(beneficiaries, ACTIVITY_PER_PAGE).get_page(request.GET.get("page"))
    return {
        "page": page,
        "page_range": page.paginator.get_elided_page_range(page.number, on_each_side=2, on_ends=1),
        "search": search,
        "rule_filter": rule_filter,
        "rule_filters": [("all", "All"), ("active", "Active"), ("paused", "Paused")],
    }


def _destinations_context(request, tab):
    context = {"tab": tab}
    if tab == "beneficiary":
        context.update(_beneficiary_list(request))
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
        "rule": wallet.split_rules.first(),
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
        messages.success(request, f"{wallet.name} created.")
        if request.POST.get("action") == "create_rule":
            # Create Rule: go straight to a new split rule with this wallet already chosen
            return redirect(f"{reverse('splits:rule_create')}?wallet={wallet.pk}")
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
def wallet_remove_view(request, pk):
    """
    Asks first, then removes the wallet (PRD 7.4, 10): only at a zero balance with nothing pending.
    The wallet is hidden, its history stays, and its split rule is paused.
    """
    wallet = _wallet_for(request, pk)
    if request.method == "POST":
        try:
            services.remove_wallet(wallet)
        except services.RemoveError as error:
            messages.error(request, str(error))
            return redirect("destinations:wallet_detail", pk=wallet.pk)
        messages.success(request, f"{wallet.name} removed. Its past transactions stay in your history.")
        return redirect("destinations:list")

    context = _wallet_detail_context(request, wallet)
    context["remove_wallet"] = wallet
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


# ---------- Beneficiaries ----------

LOOKUPS_PER_MINUTE = 20


def _beneficiary_tab_url():
    return reverse("destinations:list") + "?tab=beneficiary"


def _beneficiary_for(request, pk):
    # Removed beneficiaries are hidden, and someone else's id gives 404
    return get_object_or_404(Beneficiary, pk=pk, user=request.user, archived_at__isnull=True)


@login_required
def beneficiary_create_view(request):
    form = BeneficiaryForm(request.POST or None, user=request.user, provider=get_provider())
    if request.method == "POST" and form.is_valid():
        beneficiary = services.create_beneficiary(request.user, form.cleaned_data)
        messages.success(request, f"{beneficiary.name} saved.")
        if request.POST.get("action") == "create_rule":
            return redirect(f"{reverse('splits:rule_create')}?beneficiary={beneficiary.pk}")
        return redirect(_beneficiary_tab_url())

    context = _destinations_context(request, "beneficiary")
    context["beneficiary_form"] = form
    return render(request, "destinations/destinations.html", context)


@require_GET
@login_required
def account_lookup_view(request):
    """
    The live name check in Add beneficiary: the page calls this once 10 digits are typed.
    Limited per user per minute, because each call reaches the bank network.
    """
    count_key = f"lookups:{request.user.pk}"
    count = cache.get_or_set(count_key, 0, 60)
    if count >= LOOKUPS_PER_MINUTE:
        return JsonResponse({"ok": False, "error": "Too many checks. Please wait a minute."}, status=429)
    cache.incr(count_key)

    bank_code = request.GET.get("bank_code", "")
    number = request.GET.get("account_number", "")
    if not bank_code or not re.fullmatch(r"\d{10}", number):
        return JsonResponse({"ok": False, "error": "Choose a bank and enter 10 digits."}, status=400)
    try:
        name = get_provider().resolve_account(bank_code, number)
    except AccountNotFound:
        return JsonResponse({"ok": False, "error": "No account matches this bank and account number."})
    except ProviderError:
        return JsonResponse({"ok": False, "error": "We could not check this account right now."}, status=503)
    return JsonResponse({"ok": True, "account_name": name})


def _beneficiary_detail_context(beneficiary):
    """The beneficiary, their split rule, and every payout a split has sent them (newest first)."""
    transfers = SplitItem.objects.filter(beneficiary=beneficiary).exclude(status=SplitItem.SKIPPED).order_by("-created_at")
    return {
        "beneficiary": beneficiary,
        "rule": beneficiary.split_rules.first(),
        "transfers": transfers[:20],
        "transfer_count": transfers.count(),
        "total_sent": sum(t.amount_kobo for t in transfers if t.status == SplitItem.SUCCESSFUL),
    }


@login_required
def beneficiary_detail_view(request, pk):
    beneficiary = _beneficiary_for(request, pk)
    return render(request, "destinations/beneficiary_detail.html", _beneficiary_detail_context(beneficiary))


@login_required
def beneficiary_edit_view(request, pk):
    beneficiary = _beneficiary_for(request, pk)
    initial = {"name": beneficiary.name, "category": beneficiary.category, "narration": beneficiary.narration}
    form = BeneficiaryEditForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        services.update_beneficiary(beneficiary, " ".join(data["name"].split()), data["category"], data["narration"])
        messages.success(request, "Beneficiary updated.")
        return redirect("destinations:beneficiary_detail", pk=beneficiary.pk)

    context = _beneficiary_detail_context(beneficiary)
    context["edit_form"] = form
    return render(request, "destinations/beneficiary_detail.html", context)


@login_required
def beneficiary_remove_view(request, pk):
    """Asks first; removing hides the beneficiary but keeps its history (PRD FR-12)."""
    beneficiary = _beneficiary_for(request, pk)
    if request.method == "POST":
        services.archive_beneficiary(beneficiary)
        messages.success(request, f"{beneficiary.name} removed. Past transfers stay in your history.")
        return redirect(_beneficiary_tab_url())

    context = _destinations_context(request, "beneficiary")
    context["remove_beneficiary"] = beneficiary
    return render(request, "destinations/destinations.html", context)
