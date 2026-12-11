"""
A user's transactions: every money movement in or out of their salary account, read from the ledger.

That covers salary received (SAL-), splits to wallets and payouts to beneficiaries (SPL-), payouts that
failed and came back (-RETURNED, -REVERSED) and money moved back from a wallet (MOV-). Nothing is stored
twice: the list, receipts and the CSV statement all come from the same ledger entries.
"""
from django.db.models import Q

from ledger.models import LedgerEntry
from ledger.services import get_salary_account
from splits.models import SplitItem

SUCCESS, PENDING, FAILED = "success", "pending", "failed"
STATUS_LABELS = {SUCCESS: "Success", PENDING: "Pending", FAILED: "Failed"}


def entries_for(user):
    """The user's salary-account ledger entries, newest first."""
    return (
        LedgerEntry.objects.filter(account=get_salary_account(user))
        .select_related("transaction")
        .order_by("-transaction__created_at", "-pk")
    )


def filter_entries(entries, user, status="all", direction="all", start=None, end=None, search=""):
    """The Transactions page filters. Status only differs from Success for beneficiary payouts."""
    payouts = SplitItem.objects.filter(execution__user=user, beneficiary__isnull=False)
    pending = payouts.filter(status=SplitItem.PENDING).values("reference")
    failed = payouts.filter(status=SplitItem.FAILED).values("reference")
    if status == PENDING:
        entries = entries.filter(transaction__reference__in=pending)
    elif status == FAILED:
        entries = entries.filter(transaction__reference__in=failed)
    elif status == SUCCESS:
        entries = entries.exclude(transaction__reference__in=pending).exclude(transaction__reference__in=failed)
    if direction == "in":
        entries = entries.filter(amount_kobo__gt=0)
    elif direction == "out":
        entries = entries.filter(amount_kobo__lt=0)
    if start:
        entries = entries.filter(transaction__created_at__date__gte=start)
    if end:
        entries = entries.filter(transaction__created_at__date__lte=end)
    if search:
        entries = entries.filter(Q(transaction__reference__icontains=search) | Q(transaction__description__icontains=search))
    return entries


def filter_kind(entries, user, kind):
    """Dashboard tabs: "vaults" (wallet splits and moves back) or "transfer" (payouts and returned payouts)."""
    items = SplitItem.objects.filter(execution__user=user)
    if kind == "vaults":
        wallet_refs = items.filter(wallet__isnull=False).values("reference")
        return entries.filter(Q(transaction__reference__in=wallet_refs) | Q(transaction__reference__startswith="MOV-"))
    if kind == "transfer":
        payout_refs = items.filter(beneficiary__isnull=False).values("reference")
        return entries.filter(
            Q(transaction__reference__in=payout_refs)
            | Q(transaction__reference__endswith="-RETURNED")
            | Q(transaction__reference__endswith="-REVERSED")
        )
    return entries


def describe(entries, user):
    """Turn ledger entries into rows for people: type, status and the beneficiary or wallet involved."""
    entries = list(entries)
    items = {
        item.reference: item
        for item in SplitItem.objects.filter(
            execution__user=user, reference__in=[e.transaction.reference for e in entries]
        ).select_related("wallet", "beneficiary")
    }
    rows = []
    for entry in entries:
        reference = entry.transaction.reference
        item = items.get(reference)
        status = SUCCESS
        if reference.startswith("SAL-"):
            kind = "Salary received"
        elif reference.startswith("MOV-"):
            kind = "Moved from wallet"
        elif reference.endswith("-RETURNED") or reference.endswith("-REVERSED"):
            kind = "Payout returned"
        elif item and item.wallet_id:
            kind = "Split to wallet"
        elif item:
            kind = "Payout to beneficiary"
            status = {SplitItem.PENDING: PENDING, SplitItem.FAILED: FAILED}.get(item.status, SUCCESS)
        else:
            kind = "Other"
        rows.append({
            "entry": entry,
            "reference": reference,
            "description": entry.transaction.description,
            "date": entry.transaction.created_at,
            "amount_kobo": entry.amount_kobo,
            "kind": kind,
            "status": status,
            "status_label": STATUS_LABELS[status],
            "item": item,
        })
    return rows
