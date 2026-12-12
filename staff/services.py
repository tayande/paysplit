"""
The staff side: the numbers on Overview and Manage Users, one user's details, Pay salary and its runs.
Staff only read users' data here; the one money action is Pay salary, which is the sandbox simulator.
"""
from django.db.models import Q, Sum
from django.utils import timezone

from accounts.forms import SUPPORTED_COUNTRIES
from accounts.models import User
from audit.models import AuditLog
from audit.services import record
from destinations.models import Beneficiary, Wallet
from destinations.services import wallet_balance
from ledger.money import format_naira
from payments.models import SalaryAccount, SalaryCredit
from payments.services import SandboxOnly, simulate_salary_credit
from splits.models import SplitRule


COUNTRY_NAMES = {code: name for code, name, _ in SUPPORTED_COUNTRIES}
PENDING_KYC = ["in_progress", "pending_review", "action_required"]


def customers():
    """The people who use PaySplit: everyone who is not staff."""
    return User.objects.filter(is_staff=False)


def overview_numbers():
    users = customers()
    total = users.count()
    verified = users.filter(kyc_status=User.KYC_APPROVED).count()
    credits = SalaryCredit.objects.all()
    return {
        "total": total,
        "verified": verified,
        "rate": verified * 100 // total if total else 0,
        "pending": users.filter(kyc_status__in=PENDING_KYC).count(),
        "salary_paid": credits.aggregate(total=Sum("amount_kobo"))["total"] or 0,
        "paid_people": credits.values("salary_account__user").distinct().count(),
    }


def paid_this_month(user):
    start = timezone.localdate().replace(day=1)
    return SalaryCredit.objects.filter(salary_account__user=user, recorded_at__date__gte=start).exists()


def user_rows(users):
    """Manage Users rows: the user plus their salary account, total paid and whether this month is paid."""
    rows = []
    for user in users:
        account = SalaryAccount.objects.filter(user=user).first()
        rows.append({
            "user": user,
            "account": account,
            "total_paid": SalaryCredit.objects.filter(salary_account__user=user).aggregate(t=Sum("amount_kobo"))["t"] or 0,
            "paid": paid_this_month(user),
            "can_pay": user.is_kyc_approved and account is not None and account.status == SalaryAccount.ACTIVE,
            "payday": ordinal(user.payday_day),
            "country": COUNTRY_NAMES.get(user.country, user.country),
        })
    return rows


def user_cards(user):
    """The four cards at the top of a user's page."""
    wallets = list(Wallet.objects.filter(user=user))
    beneficiaries = Beneficiary.objects.filter(user=user, archived_at__isnull=True)
    return {
        "wallet_count": len(wallets),
        "wallet_total": sum(wallet_balance(w) for w in wallets),
        "beneficiary_count": beneficiaries.count(),
        "beneficiary_categories": beneficiaries.values("category").distinct().count(),
        "active_rules": SplitRule.objects.filter(user=user, status=SplitRule.ACTIVE).count(),
    }


def pay_salary(request, user, amount_kobo):
    """
    Pay salary (sandbox): records a salary for this user through the same code as a real payment, which
    then splits it by their rules. The salary records which admin paid it, so it shows as an admin run.
    Refused with live keys. Every attempt is written to the audit log.
    Returns (salary credit, message); the credit is None when refused.
    """
    account = SalaryAccount.objects.filter(user=user, status=SalaryAccount.ACTIVE).first()
    if account is None:
        record(AuditLog.PAY_SALARY_REFUSED, target_user=user, details="No active salary account", request=request)
        return None, f"{user.get_full_name()} has no active salary account yet."
    try:
        credit = simulate_salary_credit(
            account, amount_kobo, sender_name="PaySplit staff (sandbox)", paid_by=request.user
        )
    except (SandboxOnly, ValueError) as error:  # both are reasons to refuse, shown to staff
        record(AuditLog.PAY_SALARY_REFUSED, target_user=user, details=str(error), request=request)
        return None, str(error)
    record(AuditLog.PAY_SALARY, target_user=user, request=request,
           details=f"{format_naira(amount_kobo)}, reference {credit.ledger_transaction.reference}")
    return credit, f"{format_naira(amount_kobo)} paid to {user.get_full_name()}."


def admin_runs():
    """Salary payments made by staff from the admin area (PRD 10.6: history of admin-initiated runs)."""
    return (
        SalaryCredit.objects.filter(paid_by__isnull=False)
        .select_related("salary_account__user", "paid_by", "ledger_transaction", "split_execution")
        .order_by("-recorded_at", "-pk")
    )


def run_breakdown(credit):
    """
    One admin run's result: each rule's destination, requested and allocated amount, status or skip
    reason, and the salary left over (PRD 10.6). A rule is paid in full or not at all, so the allocated
    amount is the requested amount when it was paid (or is waiting for the bank), and zero otherwise.
    """
    execution = getattr(credit, "split_execution", None)
    items = list(execution.items.all()) if execution else []
    rows = []
    for item in items:
        allocated = item.amount_kobo if item.status in ("successful", "pending") else 0
        rows.append({"item": item, "requested": item.amount_kobo, "allocated": allocated})
    allocated_total = sum(row["allocated"] for row in rows)
    return {
        "execution": execution,
        "rows": rows,
        "allocated_total": allocated_total,
        "remaining": credit.amount_kobo - allocated_total,
    }


def search_users(users, text):
    if not text:
        return users
    return users.filter(Q(first_name__icontains=text) | Q(last_name__icontains=text) | Q(email__icontains=text))


def ordinal(day):
    if not day:
        return ""
    suffix = "th" if 11 <= day % 100 <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(day % 10, "th")
    return f"{day}{suffix}"


def beneficiaries_with_rules(user):
    return Beneficiary.objects.filter(user=user, archived_at__isnull=True).prefetch_related("split_rules").order_by("name")
