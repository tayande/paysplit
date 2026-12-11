"""
The staff side: the numbers on Overview and Manage Users, one user's details, Pay salary, and the audit log.
Staff only read users' data here; the one money action is Pay salary, which is the sandbox simulator.
"""
from django.db.models import Q, Sum
from django.utils import timezone

from accounts.forms import SUPPORTED_COUNTRIES
from accounts.models import User
from destinations.models import Beneficiary, Wallet
from destinations.services import wallet_balance
from ledger.money import format_naira
from payments.models import SalaryAccount, SalaryCredit
from payments.services import SandboxOnly, simulate_salary_credit
from splits.models import SplitRule

from .models import AuditLog

COUNTRY_NAMES = {code: name for code, name, _ in SUPPORTED_COUNTRIES}
PENDING_KYC = ["in_progress", "pending_review", "action_required"]


def audit(request, action, target_user=None, details="", actor=None):
    """Write one audit log row. `actor` is given only when nobody is signed in yet (a refused sign-in)."""
    actor = actor if actor is not None else (request.user if request.user.is_authenticated else None)
    AuditLog.objects.create(
        actor=actor,
        action=action,
        target_user=target_user,
        details=details[:300],
        ip_address=request.META.get("REMOTE_ADDR"),
    )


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
    then splits it by their rules. Refused with live keys. Every attempt is written to the audit log.
    Returns (ok, message).
    """
    account = SalaryAccount.objects.filter(user=user, status=SalaryAccount.ACTIVE).first()
    if account is None:
        audit(request, AuditLog.PAY_SALARY_REFUSED, user, "No active salary account")
        return False, f"{user.get_full_name()} has no active salary account yet."
    try:
        credit = simulate_salary_credit(account, amount_kobo, sender_name="PaySplit staff (sandbox)")
    except (SandboxOnly, ValueError) as error:  # both are reasons to refuse, shown to staff
        audit(request, AuditLog.PAY_SALARY_REFUSED, user, str(error))
        return False, str(error)
    audit(request, AuditLog.PAY_SALARY, user,
          f"{format_naira(amount_kobo)}, ledger {credit.ledger_transaction.reference}")
    return True, f"{format_naira(amount_kobo)} paid to {user.get_full_name()}. It has been split by their rules."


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
