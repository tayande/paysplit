"""
A user's transactions: every money movement in or out of their salary account, read from the ledger.

That covers salary received (SAL-), splits to wallets and payouts to beneficiaries (SPL-), payouts that
failed and came back (-RETURNED, -REVERSED) and money moved back from a wallet (MOV-). Nothing is stored
twice: the list, receipts and the CSV statement all come from the same ledger entries.
"""
from django.db.models import Q

from ledger.models import LedgerEntry
from ledger.services import get_salary_account
from payments.models import SalaryAccount, SalaryCredit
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


# Transaction types for the filter (PRD FR-22), worked out from the ledger reference
TYPE_FILTERS = [
    ("all", "All types"),
    ("salary", "Salary received"),
    ("wallet", "Wallet allocation"),
    ("beneficiary", "Beneficiary transfer"),
    ("move", "Wallet to salary account"),
    ("returned", "Returned payout"),
]


def filter_type(entries, user, type_key):
    """Keep one type of transaction (PRD FR-22)."""
    items = SplitItem.objects.filter(execution__user=user)
    if type_key == "salary":
        return entries.filter(transaction__reference__startswith="SAL-")
    if type_key == "wallet":
        return entries.filter(transaction__reference__in=items.filter(wallet__isnull=False).values("reference"))
    if type_key == "beneficiary":
        return entries.filter(transaction__reference__in=items.filter(beneficiary__isnull=False).values("reference"))
    if type_key == "move":
        return entries.filter(transaction__reference__startswith="MOV-")
    if type_key == "returned":
        return entries.filter(Q(transaction__reference__endswith="-RETURNED") | Q(transaction__reference__endswith="-REVERSED"))
    return entries


def filter_destination(entries, user, wallet=None, beneficiary=None):
    """Keep one wallet's or one beneficiary's transactions (PRD FR-22)."""
    if wallet is not None:
        refs = SplitItem.objects.filter(execution__user=user, wallet=wallet).values("reference")
        moves = LedgerEntry.objects.filter(account__wallet=wallet, transaction__reference__startswith="MOV-").values(
            "transaction__reference"
        )
        return entries.filter(Q(transaction__reference__in=refs) | Q(transaction__reference__in=moves))
    if beneficiary is not None:
        refs = list(SplitItem.objects.filter(execution__user=user, beneficiary=beneficiary).values_list("reference", flat=True))
        returned = [f"{r}-RETURNED" for r in refs] + [f"{r}-REVERSED" for r in refs]
        return entries.filter(transaction__reference__in=refs + returned)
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
    """
    Turn ledger entries into rows for people: type, status, where the money came from and went to
    (PRD FR-22), and for receipts the provider reference, fee and the split behind it (FR-23).
    """
    entries = list(entries)
    references = [e.transaction.reference for e in entries]
    base_refs = [r.removesuffix("-RETURNED").removesuffix("-REVERSED") for r in references]
    items = {
        item.reference: item
        for item in SplitItem.objects.filter(execution__user=user, reference__in=base_refs).select_related(
            "wallet", "beneficiary", "rule", "execution"
        )
    }
    credits = {
        c.ledger_transaction.reference: c
        for c in SalaryCredit.objects.filter(ledger_transaction__reference__in=references).select_related("ledger_transaction")
    }
    move_wallets = {  # the wallet each "move back to salary" came from: the other side of the same ledger transaction
        e.transaction.reference: e.account.wallet
        for e in LedgerEntry.objects.filter(
            transaction__reference__in=[r for r in references if r.startswith("MOV-")], account__wallet__isnull=False
        ).select_related("transaction", "account__wallet")
    }
    account = SalaryAccount.objects.filter(user=user).first()
    salary_label = f"Salary account ****{account.account_number[-4:]}" if account and account.account_number else "Salary account"

    rows = []
    for entry in entries:
        reference = entry.transaction.reference
        item = items.get(reference.removesuffix("-RETURNED").removesuffix("-REVERSED"))
        credit = credits.get(reference)
        status = SUCCESS
        type_key, provider_reference, fee_kobo = "other", "", None
        if reference.startswith("SAL-") and entry.amount_kobo < 0:
            kind, type_key = "Provider fee", "fee"
            source, destination = salary_label, "Payment provider fee"
        elif reference.startswith("SAL-"):
            kind, type_key = "Salary received", "salary"
            source, destination = (credit.sender_name if credit and credit.sender_name else "Employer"), salary_label
            if credit:
                provider_reference, fee_kobo = credit.provider_credit_id, credit.fee_kobo
        elif reference.startswith("MOV-"):
            wallet = move_wallets.get(reference)
            kind, type_key = "Moved from wallet", "move"
            source, destination, fee_kobo = (f"{wallet.name} wallet" if wallet else "Wallet"), salary_label, 0
        elif reference.endswith("-RETURNED") or reference.endswith("-REVERSED"):
            kind, type_key = "Payout returned", "returned"
            source = f"{item.destination_name} (returned by the bank)" if item else "Returned payout"
            destination = salary_label
        elif item and item.wallet_id:
            kind, type_key = "Split to wallet", "wallet"
            source, destination, fee_kobo = salary_label, f"{item.destination_name} wallet", 0
        elif item:
            kind, type_key = "Payout to beneficiary", "beneficiary"
            status = {SplitItem.PENDING: PENDING, SplitItem.FAILED: FAILED}.get(item.status, SUCCESS)
            b = item.beneficiary
            source = salary_label
            destination = f"{b.name} ({b.bank_name} {b.masked_account_number})" if b else item.destination_name
            provider_reference = item.reference  # sent to HePaid as the transfer's reference
        else:
            kind, source, destination = "Other", "", ""
        rows.append({
            "type_key": type_key,
            "source": source,
            "destination": destination,
            "provider_reference": provider_reference,
            "fee_kobo": fee_kobo,
            "credit": credit,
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


def statement_summary(user, start=None, end=None):
    """
    The figures for an account statement of the salary account (PRD FR-23): opening balance before the
    period, money in, money out, and closing balance. Closing = opening + in - out, so the totals
    always reconcile with the transactions listed.
    """
    entries = entries_for(user)
    before = entries.filter(transaction__created_at__date__lt=start) if start else entries.none()
    in_period = filter_entries(entries, user, start=start, end=end)
    opening = sum(e.amount_kobo for e in before)
    money_in = sum(e.amount_kobo for e in in_period if e.amount_kobo > 0)
    money_out = -sum(e.amount_kobo for e in in_period if e.amount_kobo < 0)
    return {"entries": in_period, "opening": opening, "money_in": money_in, "money_out": money_out,
            "closing": opening + money_in - money_out}
