"""
The split engine: divides a confirmed salary payment by the user's active rules.

How a salary is split:
1. Rules are taken in order: priority 1 first, 10 last; on a tie, the older rule first.
2. A percentage is a percentage of the full salary; a fixed amount is that amount.
3. A rule is paid in full or skipped: if what is left is not enough, it is skipped (never part-paid).
4. Whatever is left over stays in the salary account.

Money movements (all in the ledger, with fixed references so nothing can happen twice):
- To a wallet:      Salary -> Wallet, done at once.
- To a beneficiary: Salary -> Payouts in transit, then a HePaid transfer. When HePaid confirms it,
                    Payouts in transit -> External. If it fails, Payouts in transit -> Salary (money back).
"""
import calendar
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from audit.models import AuditLog
from audit.services import record
from ledger.services import (
    balance_of,
    get_external_account,
    get_payouts_in_transit_account,
    get_salary_account,
    transfer,
)
from ledger.money import format_naira
from notifications import services as notifications
from payments import get_provider
from payments.models import SalaryCredit
from payments.provider import ProviderError, TransferResult

from .models import SplitExecution, SplitItem, SplitRule


@dataclass
class PlannedItem:
    rule: SplitRule
    amount_kobo: int
    will_pay: bool
    reason: str = ""  # why it will be skipped


def available_for(salary_credit):
    """
    The money this salary can split: the salary after any fee the user paid, and never more than is
    actually in the salary account right now (e.g. if the user already moved some of it).
    """
    user = salary_credit.salary_account.user
    net = salary_credit.amount_kobo - salary_credit.fee_kobo
    return max(0, min(net, balance_of(get_salary_account(user))))


def plan_split(user, salary_kobo, available_kobo):
    """
    Work out what each active rule would get, without moving any money (used by the preview and the run).
    Returns (list of PlannedItem, amount left in the salary account).
    """
    rules = SplitRule.objects.filter(user=user, status=SplitRule.ACTIVE).select_related("wallet", "beneficiary")
    left = available_kobo
    plan = []
    for rule in rules:  # already in priority order (see SplitRule.Meta.ordering)
        amount = rule.amount_for(salary_kobo)
        if rule.beneficiary and rule.beneficiary.archived_at:
            plan.append(PlannedItem(rule, amount, False, "The beneficiary was removed."))
        elif rule.wallet and rule.wallet.archived_at:
            plan.append(PlannedItem(rule, amount, False, "The wallet was removed."))
        elif amount <= 0:
            plan.append(PlannedItem(rule, 0, False, "The amount is zero for this salary."))
        elif amount > left:
            # PRD FR-19: recorded as Skipped — Insufficient Funds, with the requested and available amounts
            plan.append(PlannedItem(rule, amount, False,
                                    f"Skipped — Insufficient Funds: requested {format_naira(amount)}, "
                                    f"only {format_naira(left)} available."))
        else:
            plan.append(PlannedItem(rule, amount, True))
            left -= amount
    return plan, left


def unsplit_salaries(user):
    """Salary payments of this user that have not been split yet (for Run Now)."""
    return SalaryCredit.objects.filter(salary_account__user=user, split_execution__isnull=True).order_by("recorded_at")


def split_salary(salary_credit, trigger=SplitExecution.AUTOMATIC, provider=None):
    """
    Split one salary payment by the user's active rules. Returns the SplitExecution, or None if the user
    has no active rules (the salary simply stays in the salary account; Run Now can split it later).

    Safe to call more than once: the salary payment row is locked, and a payment already split
    returns its existing run instead of splitting again.
    """
    with transaction.atomic():
        # Lock this salary payment so two requests (e.g. a webhook and Run Now) cannot split it together
        salary_credit = SalaryCredit.objects.select_for_update().get(pk=salary_credit.pk)
        existing = SplitExecution.objects.filter(salary_credit=salary_credit).first()
        if existing is not None:
            return existing

        user = salary_credit.salary_account.user
        plan, _ = plan_split(user, salary_credit.amount_kobo, available_for(salary_credit))
        if not plan:
            return None

        execution = SplitExecution.objects.create(
            user=user, salary_credit=salary_credit, salary_kobo=salary_credit.amount_kobo, trigger=trigger
        )
        salary = get_salary_account(user)
        for planned in plan:
            _create_item(execution, planned, salary)
        _update_status(execution)

    # Payouts are sent after the money is safely set aside, outside the lock: a slow bank never holds it
    provider = provider or get_provider()
    for item in execution.items.filter(status=SplitItem.PENDING):
        send_payout(item, provider)
    execution.refresh_from_db()
    return execution


def _create_item(execution, planned, salary):
    rule = planned.rule
    item = SplitItem.objects.create(
        execution=execution,
        rule=rule,
        wallet=rule.wallet,
        beneficiary=rule.beneficiary,
        destination_name=rule.destination.name,
        priority=rule.priority,
        amount_kobo=planned.amount_kobo,
        status=SplitItem.SKIPPED,
        reason=planned.reason,
        reference=f"SPL-{execution.pk}-{rule.pk}",
    )
    if not planned.will_pay:
        return item

    if rule.is_wallet_rule:
        transfer(salary, rule.wallet.ledger_account, item.amount_kobo, item.reference, f"Split to wallet {item.destination_name}")
        item.status = SplitItem.SUCCESSFUL
        item.save(update_fields=["status", "updated_at"])
        notifications.disbursement_receipt(item)
        return item
    else:
        # Set the money aside until the bank confirms the payout
        transfer(salary, get_payouts_in_transit_account(), item.amount_kobo, item.reference, f"Split to {item.destination_name}")
        item.status = SplitItem.PENDING
    item.save(update_fields=["status", "updated_at"])
    return item


def send_payout(item, provider):
    """
    Send (or check) the HePaid transfer for one beneficiary item.

    We always ask HePaid first whether a transfer with this reference already exists. Only if it does not
    do we send it, with the same fixed reference, so a retry can never pay the beneficiary twice.
    If HePaid cannot be reached, the item stays pending and is checked again later.
    """
    try:
        result = provider.get_transfer(item.reference)
        if result is None:
            beneficiary = item.beneficiary
            result = provider.send_transfer(
                item.reference,
                item.amount_kobo,
                beneficiary.bank_code,
                beneficiary.account_number,
                beneficiary.account_name,
                beneficiary.narration or "PaySplit salary split",
            )
    except ProviderError:
        return
    apply_transfer_result(item, result)


def apply_transfer_result(item, result):
    """Record what the bank said about a payout. Each outcome is posted to the ledger once."""
    with transaction.atomic():
        item = SplitItem.objects.select_for_update().get(pk=item.pk)
        user = item.execution.user

        if item.status == SplitItem.PENDING and result.status == TransferResult.SUCCEEDED:
            transfer(get_payouts_in_transit_account(), get_external_account(), item.amount_kobo,
                     f"{item.reference}-PAID", f"Paid to {item.destination_name}")
            item.status = SplitItem.SUCCESSFUL
            notifications.disbursement_receipt(item)
            record(AuditLog.PAYOUT_PAID, target_user=user,
                   details=f"{format_naira(item.amount_kobo)} to {item.destination_name}, reference {item.reference}")
        elif item.status == SplitItem.PENDING and result.status in (TransferResult.FAILED, TransferResult.REVERSED):
            transfer(get_payouts_in_transit_account(), get_salary_account(user), item.amount_kobo,
                     f"{item.reference}-RETURNED", f"Payout to {item.destination_name} failed; money returned")
            item.status = SplitItem.FAILED
            item.reason = (result.failure_reason or "The bank did not accept the transfer.")[:200]
            notifications.payout_failed(item)
            record(AuditLog.PAYOUT_FAILED, target_user=user,
                   details=f"{format_naira(item.amount_kobo)} to {item.destination_name}, reference {item.reference}: {item.reason}")
        elif item.status == SplitItem.SUCCESSFUL and result.status == TransferResult.REVERSED:
            # The bank paid, then sent the money back
            transfer(get_external_account(), get_salary_account(user), item.amount_kobo,
                     f"{item.reference}-REVERSED", f"Payout to {item.destination_name} reversed by the bank")
            item.status = SplitItem.FAILED
            item.reason = "The bank reversed the transfer."
            notifications.payout_failed(item)
            record(AuditLog.PAYOUT_FAILED, target_user=user,
                   details=f"{format_naira(item.amount_kobo)} to {item.destination_name}, reference {item.reference}: reversed")
        else:
            # Still pending, or already recorded. But if HePaid now contradicts a payout we finalised
            # (paid vs failed), that is a mismatch a person must look at (scope §5: surfaced, not ignored).
            contradicts = (item.status == SplitItem.FAILED and result.status == TransferResult.SUCCEEDED) or (
                item.status == SplitItem.SUCCESSFUL and result.status == TransferResult.FAILED
            )
            if contradicts:
                from reconciliation.models import ReconciliationAlert
                from reconciliation.services import raise_alert

                raise_alert(
                    ReconciliationAlert.PROVIDER_MISMATCH, item.reference,
                    f"We recorded {format_naira(item.amount_kobo)} to {item.destination_name} as "
                    f"{item.get_status_display().lower()}, but HePaid now says {result.status}.",
                    user=user, amount_kobo=item.amount_kobo,
                )
            return

        item.save(update_fields=["status", "reason", "updated_at"])
        _update_status(item.execution)


def check_pending_payouts(provider=None):
    """Reconciliation: ask HePaid about every payout still waiting. Returns how many were checked."""
    provider = provider or get_provider()
    items = SplitItem.objects.filter(status=SplitItem.PENDING, beneficiary__isnull=False).select_related("beneficiary")
    for item in items:
        send_payout(item, provider)
    return len(items)


def _update_status(execution):
    """
    A run's status comes from its items:
    Pending while any payout is waiting; Successful if every item was paid; Failed if none was;
    Partially Completed otherwise (some paid, some skipped or failed).
    """
    statuses = list(execution.items.values_list("status", flat=True))
    if SplitItem.PENDING in statuses:
        status = SplitExecution.PENDING
    elif all(s == SplitItem.SUCCESSFUL for s in statuses):
        status = SplitExecution.SUCCESSFUL
    elif SplitItem.SUCCESSFUL not in statuses:
        status = SplitExecution.FAILED
    else:
        status = SplitExecution.PARTIAL
    execution.status = status
    just_finished = status != SplitExecution.PENDING and execution.finished_at is None
    if just_finished:
        execution.finished_at = timezone.now()
    execution.save(update_fields=["status", "finished_at"])
    if just_finished:
        notifications.split_finished(execution)  # once per run, when its final status is known
        record(AuditLog.SPLIT_FINISHED, target_user=execution.user,
               details=f"Salary {format_naira(execution.salary_kobo)}: {execution.get_status_display()}")


# ---------- Managing rules (the Split Rules page) ----------

def activation_block(user, rule=None):
    """
    Why this user cannot activate a rule yet, or "" if they can (PRD FR-06, FR-16): activation is a
    financial instruction, so it waits for identity verification. Drafts can always be saved.
    A rule whose wallet or beneficiary was removed cannot be activated again (PRD 10: never redirected).
    """
    if not user.is_kyc_approved:
        return ("Activating a rule unlocks after your identity verification (KYC) is approved. "
                "Save it as a draft for now; you can activate it once you are verified.")
    if rule and rule.wallet and rule.wallet.archived_at:
        return f"{rule.name} cannot be activated: its wallet was removed."
    if rule and rule.beneficiary and rule.beneficiary.archived_at:
        return f"{rule.name} cannot be activated: its beneficiary was removed."
    return ""


def rule_from_data(user, data, rule=None):
    """The rule described by the form's cleaned data, not saved yet (used by the review step and by save_rule)."""
    rule = rule or SplitRule(user=user)
    rule.name = data["name"]
    rule.priority = data["priority"]
    rule.wallet = data["wallet"] if data["destination_type"] == "wallet" else None
    rule.beneficiary = data["beneficiary"] if data["destination_type"] == "beneficiary" else None
    rule.amount_type = data["amount_type"]
    rule.fixed_kobo = data["fixed_kobo"]
    rule.percent = data["percent"]
    return rule


def save_rule(user, data, status, rule=None):
    """Create a rule, or update `rule`, from the form's cleaned data."""
    rule = rule_from_data(user, data, rule)
    rule.status = status
    rule.save()
    return rule


def active_percent_total(user, exclude=None):
    """The sum of the user's active percentage rules (leaving out `exclude`, the rule being edited)."""
    rules = SplitRule.objects.filter(user=user, status=SplitRule.ACTIVE, amount_type=SplitRule.PERCENTAGE)
    if exclude is not None:
        rules = rules.exclude(pk=exclude.pk)
    return sum((rule.percent for rule in rules), Decimal("0"))


def allocated_this_month(rule):
    """Money this rule has sent this calendar month (paid, or on its way to the bank)."""
    start = timezone.now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    items = rule.items.filter(created_at__gte=start, status__in=[SplitItem.SUCCESSFUL, SplitItem.PENDING])
    return sum(item.amount_kobo for item in items)


# Colours for the allocation bar, in rule order (from the Split Rules design)
SEGMENT_COLOURS = ["#33A7F5", "#33F5F1", "#121212", "#0C466D", "#0F3795"]


def allocation_summary(user):
    """
    The card at the top of the Split Rules page. The baseline is the user's most recent salary
    (no salary yet: nothing to measure against). The bar shows what the active rules would take from it.
    """
    last = SalaryCredit.objects.filter(salary_account__user=user).order_by("-recorded_at").first()
    if last is None:
        return {"baseline": None}
    baseline = last.amount_kobo
    plan, left = plan_split(user, baseline, baseline)
    segments = [
        {
            "name": planned.rule.name,
            "amount": planned.amount_kobo,
            "width": planned.amount_kobo * 100 / baseline,
            "colour": SEGMENT_COLOURS[index % len(SEGMENT_COLOURS)],
        }
        for index, planned in enumerate(p for p in plan if p.will_pay)
    ]
    allocated = baseline - left
    return {
        "baseline": baseline,
        "allocated": allocated,
        "remainder": left,
        "percent": allocated * 100 // baseline,
        "segments": segments,
    }


def execution_totals(execution):
    """
    One split's figures for Split History (PRD FR-20): money that went to wallets, to beneficiaries
    (paid, or still on its way to the bank), and the salary left in the salary account.
    """
    to_wallets = to_beneficiaries = 0
    for item in execution.items.all():
        if item.status in (SplitItem.SUCCESSFUL, SplitItem.PENDING):
            if item.wallet_id:
                to_wallets += item.amount_kobo
            else:
                to_beneficiaries += item.amount_kobo
    return {"to_wallets": to_wallets, "to_beneficiaries": to_beneficiaries,
            "remaining": execution.salary_kobo - to_wallets - to_beneficiaries}


def salary_timing(user, today=None):
    """
    The expected salary and split dates (PRD FR-08, 10.2), and whether the salary is still awaited.
    A split runs when the salary arrives, so the expected split date is the expected salary date.
    "Awaited" means the latest expected payday (since the user joined) is in the past, with no salary
    since a few days before it. The date is only an estimate: it never runs a split on its own.
    """
    from notifications.services import next_payday
    from payments.models import SalaryCredit

    today = today or timezone.localdate()
    if not user.payday_day:
        return {"next_date": None, "awaited": False, "last_expected": None}
    year, month = today.year, today.month
    day = min(user.payday_day, calendar.monthrange(year, month)[1])
    last_expected = date(year, month, day)
    if last_expected > today:  # this month's payday hasn't come yet: the latest one was last month's
        year, month = (year - 1, 12) if month == 1 else (year, month - 1)
        last_expected = date(year, month, min(user.payday_day, calendar.monthrange(year, month)[1]))
    joined = timezone.localtime(user.date_joined).date()
    received = SalaryCredit.objects.filter(
        salary_account__user=user, recorded_at__date__gte=last_expected - timedelta(days=5)
    ).exists()
    awaited = joined <= last_expected < today and not received
    return {"next_date": next_payday(user, today), "awaited": awaited, "last_expected": last_expected}
