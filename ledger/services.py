"""
The only way money moves in PaySplit.

Other parts of the app (payments, splits) never write ledger entries themselves;
they call `transfer` or `post_transaction` here, so every rule is checked in one place.
"""
from django.db import transaction
from django.db.models import Sum

from .models import LedgerAccount, LedgerEntry, LedgerTransaction


class LedgerError(Exception):
    """Raised when a transaction breaks a ledger rule. Nothing is saved."""


# ---------- Accounts ----------

def get_external_account():
    """The one shared account that stands for money outside PaySplit."""
    account, _ = LedgerAccount.objects.get_or_create(
        kind=LedgerAccount.EXTERNAL, user=None, defaults={"name": "External"}
    )
    return account


def get_payouts_in_transit_account():
    """The one shared account for transfers sent to banks but not yet confirmed."""
    account, _ = LedgerAccount.objects.get_or_create(
        kind=LedgerAccount.PAYOUTS_IN_TRANSIT, user=None, defaults={"name": "Payouts in transit"}
    )
    return account


def get_provider_fees_account():
    """The one shared account that collects fees charged by the payment provider."""
    account, _ = LedgerAccount.objects.get_or_create(
        kind=LedgerAccount.PROVIDER_FEES, user=None, defaults={"name": "Provider fees"}
    )
    return account


def get_salary_account(user):
    """Each user has exactly one salary account in the ledger."""
    account, _ = LedgerAccount.objects.get_or_create(
        kind=LedgerAccount.SALARY, user=user, defaults={"name": f"Salary account: {user.email}"}
    )
    return account


def create_wallet_account(user, name):
    """A new savings wallet for the user. A user can have many wallets."""
    return LedgerAccount.objects.create(kind=LedgerAccount.WALLET, user=user, name=name)


# ---------- Posting ----------

def post_transaction(reference, description, movements):
    """
    Record one money movement made of several entries.

    `movements` is a list of (account, amount_kobo) pairs. Money leaving an account is negative,
    money arriving is positive, and together they must add up to zero.

    If a transaction with this reference already exists, it is returned unchanged instead of
    being recorded again. That is what makes a repeated webhook or retry harmless.
    """
    existing = LedgerTransaction.objects.filter(reference=reference).first()
    if existing is not None:
        return existing

    if len(movements) < 2:
        raise LedgerError("A transaction needs at least two entries.")

    total = 0
    for account, amount_kobo in movements:
        if type(amount_kobo) is not int:
            raise LedgerError("Amounts must be whole kobo (int), never float or Decimal.")
        if amount_kobo == 0:
            raise LedgerError("An entry cannot be zero.")
        total += amount_kobo

    if total != 0:
        raise LedgerError(f"Entries must add up to zero, but they add up to {total} kobo.")

    # All entries are saved together, or none are.
    with transaction.atomic():
        ledger_transaction = LedgerTransaction.objects.create(reference=reference, description=description)
        for account, amount_kobo in movements:
            LedgerEntry.objects.create(
                transaction=ledger_transaction, account=account, amount_kobo=amount_kobo
            )
    return ledger_transaction


def transfer(from_account, to_account, amount_kobo, reference, description):
    """Move a positive amount from one account to another (the common two-entry case)."""
    if type(amount_kobo) is not int or amount_kobo <= 0:
        raise LedgerError("A transfer amount must be a positive whole number of kobo.")
    return post_transaction(
        reference,
        description,
        [(from_account, -amount_kobo), (to_account, amount_kobo)],
    )


# ---------- Balances ----------

def balance_of(account):
    """
    An account's balance is the sum of all its entries.

    Balances are always calculated, never stored, so they can never drift from the history.
    """
    total = LedgerEntry.objects.filter(account=account).aggregate(total=Sum("amount_kobo"))["total"]
    return total or 0
