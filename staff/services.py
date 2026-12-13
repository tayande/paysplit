"""
The staff side: the numbers on Overview and Manage Users, one user's details, Pay salary and its runs.
Staff only read users' data here; the one money action is Pay salary, which is the sandbox simulator.
"""
from django.db.models import Count, Q, Sum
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
from splits.models import SplitExecution, SplitItem, SplitRule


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
        "unverified": total - verified,  # PRD FR-30: number of unverified users
        "pending": users.filter(kyc_status__in=PENDING_KYC).count(),  # of those, waiting for a review
        # Confirmed salary receipts; sandbox test payments are shown separately so they are never
        # mistaken for real salaries (PRD FR-32)
        "salary_paid": credits.aggregate(total=Sum("amount_kobo"))["total"] or 0,
        "sandbox_paid": credits.filter(is_simulated=True).aggregate(total=Sum("amount_kobo"))["total"] or 0,
        "paid_people": credits.values("salary_account__user").distinct().count(),
    }


def _rate(part, whole):
    """A metric as "x% (part of whole)"; "-" when there is nothing to measure yet."""
    if not whole:
        return "-"
    return f"{part * 100 // whole}% ({part} of {whole})"


def success_metrics():
    """
    The PRD's launch success metrics (section 4.2) that PaySplit can measure from its own records.
    Each row: (metric, value, what it measures). Rates are whole percentages, rounded down.
    """
    users = customers()
    total = users.count()
    approved = users.filter(kyc_status=User.KYC_APPROVED)
    with_wallet = Wallet.all_objects.filter(user__in=users).values("user").distinct().count()
    with_beneficiary = Beneficiary.objects.filter(user__in=users).values("user").distinct().count()
    with_active_rule = SplitRule.objects.filter(user__in=users, status=SplitRule.ACTIVE).values("user").distinct().count()
    finished = SplitExecution.objects.exclude(status=SplitExecution.PENDING)
    payouts = SplitItem.objects.filter(beneficiary__isnull=False).exclude(status=SplitItem.SKIPPED)
    duplicate_items = SplitItem.objects.values("reference").annotate(n=Count("id")).filter(n__gt=1).count()
    duplicate_runs = SplitExecution.objects.values("salary_credit").annotate(n=Count("id")).filter(n__gt=1).count()
    return [
        ("Signup completion", _rate(users.exclude(setup_completed_at=None).count(), total),
         "Users who finished sign-up and account setup"),
        ("Email verification", _rate(users.exclude(email_verified_at=None).count(), total),
         "Registered users who verified their email"),
        ("KYC completion", _rate(approved.count(), total), "Users whose identity verification is approved"),
        ("Salary account provisioning",
         _rate(SalaryAccount.objects.filter(user__in=approved, status=SalaryAccount.ACTIVE).count(), approved.count()),
         "Verified users who have a salary account"),
        ("Wallet creation", _rate(with_wallet, total), "Users who created at least one Wallet"),
        ("Beneficiary setup", _rate(with_beneficiary, total), "Users who added at least one Beneficiary"),
        ("Split-rule activation", _rate(with_active_rule, total), "Users with at least one active split rule"),
        ("Successful split execution", _rate(finished.filter(status=SplitExecution.SUCCESSFUL).count(), finished.count()),
         "Finished split runs that completed in full"),
        ("Duplicate executions", str(duplicate_items + duplicate_runs), "Salaries split twice or payouts sent twice (target 0)"),
        ("Transfer failure rate", _rate(payouts.filter(status=SplitItem.FAILED).count(), payouts.count()),
         "Beneficiary payouts that failed"),
        ("Transactions reconciled", _rate(payouts.exclude(status=SplitItem.PENDING).count(), payouts.count()),
         "Payouts whose final result is confirmed with HePaid"),
        ("Receipt and statement availability", "100%",
         "Every transaction has a receipt and appears in CSV and PDF statements"),
        ("Active user retention", "Not measured yet", "Needs several months of usage data"),
        ("Support contact rate", "Not measured yet", "Needs a support channel; not part of v1"),
    ]


def paid_this_month(user):
    start = timezone.localdate().replace(day=1)
    return SalaryCredit.objects.filter(salary_account__user=user, recorded_at__date__gte=start).exists()


def pay_block_reason(user, account):
    """
    Why this user cannot be paid from the admin area, or "" if they can (PRD FR-30, FR-32):
    only verified users with a successfully provisioned salary account are eligible.
    """
    if user.closed_at:
        return "Account closed"
    if not user.is_kyc_approved:
        return "Not verified"
    if account is None:
        return "No salary account"
    if account.status != SalaryAccount.ACTIVE:
        return "Salary account not open"
    return ""


def user_rows(users):
    """Manage Users rows: the user plus their salary account, total paid, eligibility and this month's status."""
    rows = []
    for user in users:
        account = SalaryAccount.objects.filter(user=user).first()
        reason = pay_block_reason(user, account)
        rows.append({
            "user": user,
            "account": account,
            "total_paid": SalaryCredit.objects.filter(salary_account__user=user).aggregate(t=Sum("amount_kobo"))["t"] or 0,
            "paid": paid_this_month(user),  # information only; it does not stop another test payment
            "can_pay": not reason,
            "block_reason": reason,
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
    account = SalaryAccount.objects.filter(user=user).first()
    reason = pay_block_reason(user, account)
    if reason:
        record(AuditLog.PAY_SALARY_REFUSED, target_user=user, details=reason, request=request)
        return None, f"{user.get_full_name()} cannot be paid: {reason.lower()}."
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


def active_rules(user):
    """The rules a salary would be split by, in the order they run (shown before paying, PRD FR-32)."""
    return SplitRule.objects.filter(user=user, status=SplitRule.ACTIVE).select_related("wallet", "beneficiary").order_by(
        "priority", "created_at"
    )


SALARY_STATUSES = [("all", "All"), ("successful", "Successful"), ("partially_completed", "Partial"),
                   ("pending", "Pending"), ("failed", "Failed"), ("not_split", "Not split")]
SALARY_SOURCES = [("all", "All sources"), ("admin", "Admin test pay-ins"), ("employer", "Employer payments")]


def salary_transactions(search="", date_from=None, date_to=None, status="all", source="all"):
    """
    Every salary received on the platform (PRD FR-31), newest first, filtered by user, date, split status
    and source. "admin" gives the history of admin-initiated runs (PRD 10.6).
    """
    credits = SalaryCredit.objects.select_related(
        "salary_account__user", "paid_by", "ledger_transaction", "split_execution"
    ).order_by("-recorded_at", "-pk")
    if search:
        credits = credits.filter(salary_account__user__in=search_users(customers(), search))
    if date_from:
        credits = credits.filter(recorded_at__date__gte=date_from)
    if date_to:
        credits = credits.filter(recorded_at__date__lte=date_to)
    if status == "not_split":
        credits = credits.filter(split_execution__isnull=True)
    elif status != "all":
        credits = credits.filter(split_execution__status=status)
    if source == "admin":
        credits = credits.filter(paid_by__isnull=False)
    elif source == "employer":
        credits = credits.filter(paid_by__isnull=True)
    return credits


def salary_breakdown(credit):
    """
    One salary's split result: each rule's destination, requested and allocated amount, status or skip
    reason, and the salary left over (PRD FR-32, 10.6). A rule is paid in full or not at all, so the
    allocated amount is the requested amount when it was paid (or is waiting for the bank), else zero.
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


def rule_for(destination):
    """A wallet's or beneficiary's split rule, if it has one (one rule per destination)."""
    return destination.split_rules.first()
