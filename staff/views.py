import datetime

from django.contrib import messages
from django.contrib.auth import authenticate, login, logout, update_session_auth_hash
from django.contrib.auth.forms import PasswordChangeForm
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from accounts import services as account_services
from accounts.views import REMEMBER_ME_SECONDS
from accounts.forms import DIAL_CODES, SUPPORTED_COUNTRIES, LoginForm
from accounts.models import User
from audit.models import AuditLog
from audit.services import record
from notifications import services as notifications
from reconciliation import services as reconciliation
from reconciliation.models import ReconciliationAlert
from destinations.models import Wallet
from destinations.services import wallet_balance
from kyc.models import KycVerification
from ledger.models import LedgerEntry
from payments.models import SalaryAccount, SalaryCredit
from splits.models import SplitExecution, SplitRule
from splits.services import allocated_this_month
from transactions import services as transaction_services

from . import services
from .access import staff_required
from .forms import PaySalaryForm, StaffProfileForm

PER_PAGE = 10
TABS = [
    ("transactions", "Transactions"),
    ("split", "Split"),
    ("wallets", "Wallets"),
    ("beneficiary", "Beneficiary"),
    ("profile", "Profile & Verification"),
]


def _paged(request, items):
    page = Paginator(items, PER_PAGE).get_page(request.GET.get("page"))
    return page, page.paginator.get_elided_page_range(page.number, on_each_side=2, on_ends=1)


# ---------- Sign in / out ----------

def login_view(request):
    """
    Admin Login (Figma "Admin Login"). Only staff accounts get in; anyone else sees the same
    "incorrect" message (nothing reveals which emails are staff). Uses the same 5-try lockout as users.
    """
    if request.user.is_authenticated and request.user.is_staff:
        return redirect("staff:overview")
    form = LoginForm(request.POST or None)
    error = ""
    if request.method == "POST" and form.is_valid():
        email = form.cleaned_data["email"].strip().lower()
        if account_services.login_locked(email):
            error = "Too many failed attempts. Try again in 15 minutes or reset your password."
        else:
            user = authenticate(request, email=email, password=form.cleaned_data["password"])
            if user is None or not user.is_staff:
                account_services.record_login_failure(email)
                record(AuditLog.STAFF_LOGIN_REFUSED, actor=user, details=email, request=request)
                error = "Incorrect email or password."
            else:
                account_services.clear_login_failures(email)
                login(request, user)
                request.session.set_expiry(REMEMBER_ME_SECONDS if form.cleaned_data["remember"] else 0)
                record(AuditLog.STAFF_LOGIN, request=request)
                notifications.new_sign_in(request, user)  # security alert (scope §6)
                return redirect("staff:overview")
    return render(request, "staff/login.html", {"form": form, "error": error})


@require_POST
def logout_view(request):
    logout(request)
    return redirect("staff:login")


# ---------- Overview ----------

@staff_required
def overview_view(request):
    """Overview (Figma "Admin Dashboard"): four totals, the newest users and the newest salary payments."""
    users = services.customers()
    user_search = request.GET.get("uq", "").strip()
    pay_search = request.GET.get("pq", "").strip()
    recent_users = services.search_users(users, user_search).order_by("-date_joined")[:7]
    payments = SalaryCredit.objects.select_related("salary_account__user", "ledger_transaction").order_by("-recorded_at")
    if pay_search:
        payments = payments.filter(salary_account__user__in=services.search_users(users, pay_search))
    return render(request, "staff/overview.html", {
        "numbers": services.overview_numbers(),
        "metrics": services.success_metrics(),
        "open_alerts": reconciliation.open_alerts().count(),
        "recent_users": recent_users,
        "user_total": users.count(),
        "payments": payments[:7],
        "payment_total": SalaryCredit.objects.count(),
        "user_search": user_search,
        "pay_search": pay_search,
    })


# ---------- Manage Users ----------

def _users_context(request):
    users = services.customers().order_by("-date_joined")
    kyc = request.GET.get("kyc", "all")
    if kyc == "verified":
        users = users.filter(kyc_status=User.KYC_APPROVED)
    elif kyc == "unverified":
        users = users.exclude(kyc_status=User.KYC_APPROVED)
    else:
        kyc = "all"
    search = request.GET.get("q", "").strip()
    users = services.search_users(users, search)
    page, page_range = _paged(request, users)
    return {
        "numbers": services.overview_numbers(),
        "metrics": services.success_metrics(),
        "rows": services.user_rows(page.object_list),
        "page": page,
        "page_range": page_range,
        "kyc": kyc,
        "search": search,
    }


@staff_required
def users_view(request):
    return render(request, "staff/users.html", _users_context(request))


@staff_required
def pay_salary_view(request, pk):
    """
    Pay salary (sandbox): GET shows the confirmation pop-up over Manage Users; POST pays.
    The amount starts at the user's expected salary and can be changed.
    """
    user = get_object_or_404(services.customers(), pk=pk)
    initial = {"amount": f"{user.expected_salary_kobo // 100:,}" if user.expected_salary_kobo else ""}
    form = PaySalaryForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        credit, message = services.pay_salary(request, user, form.cleaned_data["amount"])
        if credit is None:
            messages.error(request, message)
            return redirect("staff:users")
        messages.success(request, message)
        return redirect("staff:salary_detail", pk=credit.pk)  # straight to the split breakdown
    context = _users_context(request)
    context.update({
        "pay_user": user,
        "pay_form": form,
        "pay_account": SalaryAccount.objects.filter(user=user).first(),
        "pay_block": services.pay_block_reason(user, SalaryAccount.objects.filter(user=user).first()),
        "pay_rules": services.active_rules(user),
        "already_paid": services.paid_this_month(user),
    })
    return render(request, "staff/users.html", context)


# ---------- One user ----------

@staff_required
def user_detail_view(request, pk):
    """
    A user's details (Figma "Manage Users" detail screens): header, four cards and five tabs.
    Read-only: staff can see a user's money settings but not change them. Each view is audited.
    """
    user = get_object_or_404(services.customers(), pk=pk)
    tab = request.GET.get("tab", "transactions")
    tab = tab if tab in dict(TABS) else "transactions"
    if "page" not in request.GET and "q" not in request.GET and "filter" not in request.GET:
        record(AuditLog.VIEW_USER, target_user=user, details=f"Opened the {dict(TABS)[tab]} tab", request=request)

    context = {
        "member": user,
        "tabs": TABS,
        "tab": tab,
        "cards": services.user_cards(user),
        "payday": services.ordinal(user.payday_day),
        "country_name": services.COUNTRY_NAMES.get(user.country, user.country),
        "search": request.GET.get("q", "").strip(),
        "filter": request.GET.get("filter", "all"),
    }
    context.update(_tab_context(request, user, tab, context["search"], context["filter"]))
    return render(request, "staff/user_detail.html", context)


def _tab_context(request, user, tab, search, chosen):
    if tab == "transactions":
        kind = {"wallet": "vaults", "beneficiary": "transfer"}.get(chosen, "all")
        entries = transaction_services.entries_for(user)
        entries = transaction_services.filter_kind(entries, user, kind)
        entries = transaction_services.filter_entries(entries, user, search=search)
        page, page_range = _paged(request, entries)
        return {"rows": transaction_services.describe(page.object_list, user), "page": page, "page_range": page_range,
                "filters": [("all", "All"), ("wallet", "Wallet"), ("beneficiary", "Beneficiary")]}

    if tab == "split":
        rules = SplitRule.objects.filter(user=user).select_related("wallet", "beneficiary")
        if chosen in ("active", "paused"):
            rules = rules.filter(status=chosen)
        if search:
            rules = rules.filter(name__icontains=search)
        page, page_range = _paged(request, rules.order_by("priority", "created_at"))
        # Split history (PRD FR-30, FR-31): each salary split for this user, newest first
        executions = SplitExecution.objects.filter(user=user).select_related("salary_credit")[:20]
        return {"rows": [{"rule": r, "this_month": allocated_this_month(r)} for r in page.object_list],
                "executions": executions,
                "page": page, "page_range": page_range,
                "filters": [("all", "All"), ("active", "Active"), ("paused", "Paused")]}

    if tab == "wallets":
        wallets = list(Wallet.all_objects.filter(user=user))  # removed wallets keep their history
        entries = LedgerEntry.objects.filter(account__wallet__in=wallets).select_related("transaction", "account__wallet")
        if chosen == "in":
            entries = entries.filter(amount_kobo__gt=0)
        elif chosen == "out":
            entries = entries.filter(amount_kobo__lt=0)
        if search:
            entries = entries.filter(transaction__description__icontains=search)
        page, page_range = _paged(request, entries.order_by("-transaction__created_at", "-pk"))
        cards = []
        for wallet in wallets:
            balance = wallet_balance(wallet)
            percent = min(100, balance * 100 // wallet.target_kobo) if wallet.target_kobo else None
            cards.append({"wallet": wallet, "balance": balance, "percent": percent, "rule": services.rule_for(wallet)})
        return {"wallet_cards": cards, "rows": page.object_list, "page": page, "page_range": page_range,
                "filters": [("all", "All"), ("in", "Money in"), ("out", "Money out")]}

    if tab == "beneficiary":
        beneficiaries = services.beneficiaries_with_rules(user)
        if chosen in ("active", "paused"):
            beneficiaries = beneficiaries.filter(split_rules__status=chosen)
        if search:
            beneficiaries = beneficiaries.filter(name__icontains=search)
        page, page_range = _paged(request, beneficiaries)
        return {"rows": page.object_list, "page": page, "page_range": page_range,
                "filters": [("all", "All"), ("active", "Active"), ("paused", "Paused")]}

    # Profile & Verification: masked identifiers only (the full BVN/NIN was never stored)
    return {
        "account": SalaryAccount.objects.filter(user=user).first(),
        "verifications": KycVerification.objects.filter(user=user)[:5],
    }


# ---------- Salary transactions (all salaries, including admin pay-ins) ----------

def _date(text):
    """A yyyy-mm-dd date from the filter, or None if empty or not a date."""
    try:
        return datetime.date.fromisoformat(text) if text else None
    except ValueError:
        return None


@staff_required
def salary_list_view(request):
    """
    Salary transactions (PRD FR-31, 10.6): every salary on the platform, searchable by user and filtered by
    date, split status and source. The "Admin test pay-ins" source is the history of admin-initiated runs.
    """
    search = request.GET.get("q", "").strip()
    date_from, date_to = _date(request.GET.get("from", "")), _date(request.GET.get("to", ""))
    status = request.GET.get("status", "all")
    status = status if status in dict(services.SALARY_STATUSES) else "all"
    source = request.GET.get("source", "all")
    source = source if source in dict(services.SALARY_SOURCES) else "all"
    credits = services.salary_transactions(search, date_from, date_to, status, source)
    page, page_range = _paged(request, credits)
    return render(request, "staff/salaries.html", {
        "page": page, "page_range": page_range, "search": search, "status": status, "source": source,
        "date_from": date_from, "date_to": date_to,
        "statuses": services.SALARY_STATUSES, "sources": services.SALARY_SOURCES,
    })


@staff_required
def salary_detail_view(request, pk):
    """
    One salary (PRD FR-31, FR-32): amounts submitted and confirmed, provider reference, who paid it
    (for an admin pay-in), and the split breakdown.
    """
    credit = get_object_or_404(services.salary_transactions(), pk=pk)
    context = {"credit": credit, "member": credit.salary_account.user}
    context.update(services.salary_breakdown(credit))
    return render(request, "staff/salary_detail.html", context)


# ---------- Reconciliation alerts ----------

@staff_required
def alerts_view(request):
    """
    Needs attention (scope §5 "Reconciliation": mismatches are surfaced): open reconciliation alerts with
    the user, amount, reference and age, plus the last closed ones. Staff close an alert with a note.
    """
    if request.method == "POST":
        alert = get_object_or_404(ReconciliationAlert, pk=request.POST.get("alert"), resolved_at__isnull=True)
        note = request.POST.get("note", "").strip()
        if not note:
            messages.error(request, "Add a note saying what was checked or done before closing the alert.")
        else:
            reconciliation.close_alert(alert, note, by=request.user)
            record(AuditLog.ALERT_RESOLVED, target_user=alert.user, request=request,
                   details=f"{alert.get_kind_display()} {alert.reference}: {note}")
            messages.success(request, "The alert was closed.")
        return redirect("staff:alerts")
    closed = ReconciliationAlert.objects.filter(resolved_at__isnull=False).select_related("user", "resolved_by")[:20]
    return render(request, "staff/alerts.html", {"alerts": reconciliation.open_alerts(), "closed": closed})


# ---------- Audit log ----------

@staff_required
def audit_log_view(request):
    """The audit log, read-only (scope §6): who did what and when. Search by person or details; filter by action."""
    entries = AuditLog.objects.select_related("actor", "target_user")
    search = request.GET.get("q", "").strip()
    if search:
        entries = entries.filter(
            Q(actor__email__icontains=search) | Q(target_user__email__icontains=search) | Q(details__icontains=search)
        )
    action = request.GET.get("action", "")
    if action in dict(AuditLog.ACTION_CHOICES):
        entries = entries.filter(action=action)
    else:
        action = ""
    page, page_range = _paged(request, entries)
    return render(request, "staff/audit_log.html", {
        "page": page, "page_range": page_range, "search": search, "action": action,
        "actions": AuditLog.ACTION_CHOICES,
    })


# ---------- Settings ----------

def _national(user):
    """The saved phone number without its dialling code, for the phone box (e.g. +2348034567890 -> 8034567890)."""
    dial = DIAL_CODES.get(user.country, "")
    number = user.phone_number or ""
    return number[len(dial):] if dial and number.startswith(dial) else number


@staff_required
def settings_view(request):
    """Admin settings (PRD FR-33): first name, last name, phone number and password. Changes are audited."""
    staff_user = request.user
    profile_form = StaffProfileForm(
        request.POST if request.POST.get("form") == "profile" else None,
        initial={
            "first_name": staff_user.first_name,
            "last_name": staff_user.last_name,
            "country": staff_user.country or "NG",
            "phone_number": _national(staff_user),
        },
    )
    password_form = PasswordChangeForm(staff_user, request.POST if request.POST.get("form") == "password" else None)
    password_form.fields["old_password"].widget.attrs.pop("autofocus", None)  # don't jump down the page on load

    if request.method == "POST" and request.POST.get("form") == "profile" and profile_form.is_valid():
        data = profile_form.cleaned_data
        staff_user.first_name = data["first_name"].strip()
        staff_user.last_name = data["last_name"].strip()
        staff_user.country = data["country"]
        staff_user.phone_number = data["phone_number"]
        staff_user.save(update_fields=["first_name", "last_name", "country", "phone_number"])
        record(AuditLog.UPDATE_PROFILE, details="Name and phone number", request=request)
        messages.success(request, "Your details were saved.")
        return redirect("staff:settings")

    if request.method == "POST" and request.POST.get("form") == "password" and password_form.is_valid():
        password_form.save()
        update_session_auth_hash(request, password_form.user)  # stay signed in after the change
        record(AuditLog.CHANGE_PASSWORD, request=request)
        notifications.password_changed(staff_user)
        messages.success(request, "Your password was changed.")
        return redirect("staff:settings")

    return render(request, "staff/settings.html", {
        "profile_form": profile_form,
        "password_form": password_form,
        "countries": SUPPORTED_COUNTRIES,
        "dial_code": DIAL_CODES.get(profile_form["country"].value() or "NG", "+234"),
    })
