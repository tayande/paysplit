"""
Wallet and beneficiary actions.

Money still only moves through the ledger: this file calls ledger.services, it never writes entries itself.
"""
import uuid

from django.db import transaction
from django.db.models import Q, Sum
from django.utils import timezone

from ledger.models import LedgerAccount, LedgerEntry, LedgerTransaction
from ledger.services import balance_of, get_salary_account, transfer

from .models import Beneficiary, Wallet


class MoveError(Exception):
    """Raised when money cannot be moved out of a wallet. Nothing is saved."""


def create_wallet(user, name, category, accent_color, target_kobo=None, description=""):
    """Create the wallet and its own ledger account together, so neither exists without the other."""
    with transaction.atomic():
        account = LedgerAccount.objects.create(kind=LedgerAccount.WALLET, user=user, name=f"Wallet: {name}")
        return Wallet.objects.create(
            user=user,
            name=name,
            category=category,
            accent_color=accent_color,
            target_kobo=target_kobo,
            description=description,
            ledger_account=account,
        )


def update_wallet(wallet, name, category, accent_color, target_kobo, description):
    """Edit Wallet. Only details change; money is never touched here."""
    with transaction.atomic():
        wallet.name = name
        wallet.category = category
        wallet.accent_color = accent_color
        wallet.target_kobo = target_kobo
        wallet.description = description
        wallet.save()
        wallet.ledger_account.name = f"Wallet: {name}"
        wallet.ledger_account.save(update_fields=["name"])
    return wallet


def new_move_reference():
    """A unique reference for one Move to Salary Account, e.g. MOV-3F2A9C0B1D4E5F60718A."""
    return "MOV-" + uuid.uuid4().hex[:20].upper()


def wallet_balance(wallet):
    """What is in the wallet now: the sum of its ledger entries."""
    return balance_of(wallet.ledger_account)


def wallet_totals(wallet):
    """
    Totals for the wallet detail page, all calculated from the ledger:
    allocated = everything that ever came in, moved_back = everything that went back to the salary account.
    """
    totals = LedgerEntry.objects.filter(account=wallet.ledger_account).aggregate(
        allocated=Sum("amount_kobo", filter=Q(amount_kobo__gt=0)),
        moved_back=Sum("amount_kobo", filter=Q(amount_kobo__lt=0)),
    )
    allocated = totals["allocated"] or 0
    moved_back = -(totals["moved_back"] or 0)
    return {"balance": allocated - moved_back, "allocated": allocated, "moved_back": moved_back}


def target_percent(wallet, balance_kobo):
    """How far the wallet is towards its target, 0 to 100. None when the wallet has no target."""
    if not wallet.target_kobo:
        return None
    return min(100, balance_kobo * 100 // wallet.target_kobo)


def move_to_salary(wallet, amount_kobo, reference):
    """
    Move money from a wallet back to the user's salary account.

    `reference` comes from the form, so a double-click or a refresh sends the same reference,
    and the ledger records the move only once.
    """
    # Checked here, not only in the page, so a direct request cannot skip it (PRD FR-06)
    if not wallet.user.is_kyc_approved:
        raise MoveError("Complete identity verification (KYC) before moving money.")
    if type(amount_kobo) is not int or amount_kobo <= 0:
        raise MoveError("Enter an amount greater than zero.")

    with transaction.atomic():
        # Lock the wallet row so two moves at the same moment cannot both spend the same money
        Wallet.objects.select_for_update().get(pk=wallet.pk)

        already_done = LedgerTransaction.objects.filter(reference=reference).first()
        if already_done is not None:
            return already_done

        available = wallet_balance(wallet)
        if amount_kobo > available:
            raise MoveError("That is more than the wallet's available balance.")

        return transfer(
            wallet.ledger_account,
            get_salary_account(wallet.user),
            amount_kobo,
            reference,
            f"Moved from {wallet.name} to salary account",
        )


class RemoveError(Exception):
    """The wallet cannot be removed yet; the message says why."""


def remove_wallet(wallet):
    """
    Remove a wallet (PRD 7.4, 10). Only allowed at a zero balance with nothing pending, so no money is
    ever stranded. The wallet is hidden, not deleted: its ledger history stays for statements and audits,
    and its split rule is paused so it is never silently redirected.
    """
    from splits.models import SplitItem, SplitRule

    if wallet_balance(wallet) != 0:
        raise RemoveError("Move the money in this wallet back to your salary account first. Only an empty wallet can be removed.")
    if SplitItem.objects.filter(wallet=wallet, status=SplitItem.PENDING).exists():
        raise RemoveError("This wallet has a pending transaction. Try again once it has finished.")
    with transaction.atomic():
        wallet.archived_at = timezone.now()
        wallet.save(update_fields=["archived_at"])
        SplitRule.objects.filter(wallet=wallet).exclude(status=SplitRule.DRAFT).update(status=SplitRule.PAUSED)


def archive_beneficiary(beneficiary):
    """'Delete' only hides the beneficiary; its history stays for statements and audits."""
    if beneficiary.archived_at is None:
        beneficiary.archived_at = timezone.now()
        beneficiary.save(update_fields=["archived_at"])


def create_beneficiary(user, data):
    """Save a beneficiary from a checked BeneficiaryForm. Saving never sends money (PRD FR-12)."""
    return Beneficiary.objects.create(
        user=user,
        name=data["name"],
        bank_code=data["bank_code"],
        bank_name=data["bank_name"],
        account_number=data["account_number"],
        account_name=data["account_name"],
        category=data["category"],
        narration=data.get("narration", ""),
    )


def update_beneficiary(beneficiary, name, category, narration):
    beneficiary.name = name
    beneficiary.category = category
    beneficiary.narration = narration
    beneficiary.save(update_fields=["name", "category", "narration"])
    return beneficiary
