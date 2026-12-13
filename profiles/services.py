"""Profile & Settings rules (PRD FR-25): what is shown, and when an account may be closed."""
from django.contrib.auth import logout
from django.utils import timezone

from audit.models import AuditLog
from audit.services import record
from destinations.models import Wallet
from destinations.services import wallet_balance
from ledger.money import format_naira
from ledger.services import balance_of, get_salary_account
from splits.models import SplitItem, SplitRule

from . import photos


def account_id(user):
    """The ID shown on the profile card, e.g. USER0000042."""
    return f"USER{user.pk:07d}"


def verification_next_step(user):
    """What the user still has to do for identity verification, or "" when approved (PRD FR-25)."""
    return {
        "not_started": "Verify your identity to unlock your salary account and splits.",
        "in_progress": "Finish your identity verification to unlock your salary account.",
        "pending_review": "Your verification is being reviewed. We will let you know the result.",
        "action_required": "Your verification needs attention. Please try again.",
        "rejected": "We could not verify your identity. Please try again with your BVN or NIN.",
    }.get(user.kyc_status, "")


def wallet_rows(user):
    return [{"wallet": wallet, "balance": wallet_balance(wallet)} for wallet in Wallet.objects.filter(user=user)]


def close_block_reason(user):
    """
    Why the account cannot be closed yet, or "" if it can. The policy: no money may be left behind or
    still on its way, so the salary account and every wallet must be at zero and no payout may be pending.
    """
    salary = balance_of(get_salary_account(user))
    if salary:
        return f"Your salary account still holds {format_naira(salary)}."
    wallets_total = sum(row["balance"] for row in wallet_rows(user))
    if wallets_total:
        return f"Your wallets still hold {format_naira(wallets_total)}."
    if SplitItem.objects.filter(execution__user=user, status=SplitItem.PENDING).exists():
        return "A payout to a beneficiary is still waiting for the bank."
    return ""


def close_account(request):
    """
    Close the signed-in user's account (PRD FR-25). Their split rules are paused so nothing runs again,
    the account can no longer sign in, and every financial record is kept: nothing is deleted.
    """
    user = request.user
    paused = SplitRule.objects.filter(user=user, status=SplitRule.ACTIVE).update(status=SplitRule.PAUSED)
    user.closed_at = timezone.now()
    user.is_active = False
    user.save(update_fields=["closed_at", "is_active"])
    if user.photo_public_id:
        photos.remove_photo(user)  # the photo is personal data, not a financial record
    record(AuditLog.ACCOUNT_CLOSED, target_user=user, request=request, details=f"{paused} active rule(s) paused")
    logout(request)
