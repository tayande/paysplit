from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from destinations import services as destination_services
from destinations.forms import BeneficiaryForm, WalletForm
from destinations.models import Beneficiary, Wallet
from payments import get_provider
from splits import services as split_services
from splits.forms import SplitRuleForm
from splits.models import SplitRule
from transactions import services as transaction_services

from . import services
from .forms import IncomeForm

ACTIVITY_ROWS = 5
# "Configure your Salary Partitions": the steps in order, with their titles from the design.
# The design's "Link Account" step (card or direct debit) is left out: salary arrives from the employer
# into the salary account, so PaySplit never needs to charge the user's card or bank.
STEPS = [
    ("income", "Income", "Salary Info"),
    ("wallets", "Wallets", "Savings Pocket"),
    ("recipients", "Recipients", "Beneficiary"),
    ("rules", "Rules", "Split Strategy"),
]
STEP_KEYS = [key for key, _, _ in STEPS]


def _activity(request):
    """The Recent Activity & Splits table: the newest few transactions, with search and the All / Vaults / Transfer tabs."""
    kind = request.GET.get("activity", "all")
    kind = kind if kind in ("vaults", "transfer") else "all"
    search = request.GET.get("q", "").strip()
    entries = transaction_services.entries_for(request.user)
    entries = transaction_services.filter_kind(entries, request.user, kind)
    entries = transaction_services.filter_entries(entries, request.user, search=search)
    return {
        "activity_rows": transaction_services.describe(entries[:ACTIVITY_ROWS], request.user),
        "activity_total": entries.count(),
        "activity_kind": kind,
        "activity_search": search,
    }


def _page(request, extra=None):
    context = services.dashboard_context(request.user)
    context.update(_activity(request))
    context.update(extra or {})
    return render(request, "dashboard/dashboard.html", context)


def _needs_setup(user):
    return user.is_kyc_approved and user.setup_completed_at is None


@login_required
def dashboard_view(request):
    """The dashboard. After identity verification, the setup steps open over it until finished or closed."""
    if _needs_setup(request.user):
        return redirect("dashboard:setup", step="income")
    # "Complete Onboarding" opens the onboarding panel over the dashboard
    return _page(request, {"show_onboarding": request.GET.get("panel") == "onboarding"})


def _step_context(step):
    index = STEP_KEYS.index(step)
    steps = [
        {"key": key, "title": title, "hint": hint, "state": "done" if i < index else ("current" if i == index else "todo")}
        for i, (key, title, hint) in enumerate(STEPS)
    ]
    previous = STEP_KEYS[index - 1] if index > 0 else None
    return {"setup_step": step, "setup_steps": steps, "setup_previous": previous}


def _next_step(step):
    index = STEP_KEYS.index(step)
    return reverse("dashboard:setup", args=[STEP_KEYS[index + 1]])


@login_required
def setup_view(request, step):
    """
    One step of "Configure your Salary Partitions". Each step saves what it collects with the same
    forms and services as the main pages (wallets, beneficiaries, rules), so the rules are checked once.
    "Skip" moves on without saving; the last step finishes setup.
    """
    if step not in STEP_KEYS:
        raise Http404
    user = request.user
    if not user.is_kyc_approved:
        messages.info(request, "Setup opens once identity verification (KYC) is approved.")
        return redirect("kyc:identity")

    posted = request.method == "POST"
    if posted and request.POST.get("action") == "skip":
        return redirect(_next_step(step)) if step != "rules" else _finish(request)

    data = request.POST if posted else None
    if step == "income":
        form = IncomeForm(data, user=user)
        if posted and form.is_valid():
            user.employer = form.cleaned_data["employer"]
            user.expected_salary_kobo = form.cleaned_data["salary"]
            user.payday_day = form.cleaned_data["payday_day"]
            user.save(update_fields=["employer", "expected_salary_kobo", "payday_day"])
            return redirect(_next_step(step))

    elif step == "wallets":
        form = WalletForm(data, user=user)
        if posted and not request.POST.get("name", "").strip() and Wallet.objects.filter(user=user).exists():
            return redirect(_next_step(step))  # already has wallets and left this blank: nothing to add
        if posted and form.is_valid():
            d = form.cleaned_data
            destination_services.create_wallet(user, d["name"], d["category"], d["accent_color"], d["target_kobo"], d["description"])
            return redirect(_next_step(step))

    elif step == "recipients":
        has_any = Beneficiary.objects.filter(user=user, archived_at__isnull=True).exists()
        if posted and not request.POST.get("account_number", "").strip() and has_any:
            return redirect(_next_step(step))
        form = BeneficiaryForm(data, user=user, provider=get_provider())
        if posted and form.is_valid():
            destination_services.create_beneficiary(user, form.cleaned_data)
            return redirect(_next_step(step))

    else:  # rules
        form = SplitRuleForm(data, user=user)
        if posted and not request.POST.get("name", "").strip() and SplitRule.objects.filter(user=user).exists():
            return _finish(request)
        if posted and form.is_valid() and form.check_percent_total(SplitRule.ACTIVE):
            split_services.save_rule(user, form.cleaned_data, SplitRule.ACTIVE)
            return _finish(request)

    return _page(request, {**_step_context(step), "setup_form": form})


def _finish(request):
    request.user.setup_completed_at = timezone.now()
    request.user.save(update_fields=["setup_completed_at"])
    messages.success(request, "Your salary partitions are set up. You can change anything later.")
    return redirect("dashboard:home")


@login_required
@require_POST
def setup_close_view(request):
    """Closing the setup (X) finishes it for now; "Configure" on the dashboard opens it again."""
    request.user.setup_completed_at = timezone.now()
    request.user.save(update_fields=["setup_completed_at"])
    return redirect("dashboard:home")
