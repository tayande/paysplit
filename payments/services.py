"""
Salary account actions. Money is recorded only through the ledger, and every salary payment uses the
provider's credit id as its unique reference, so the same payment can never be counted twice,
whether it arrives by webhook, by sync, or both (PRD FR-07, FR-28).
"""
import logging
import uuid

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from ledger.services import get_external_account, get_provider_fees_account, get_salary_account, post_transaction

from .models import SalaryAccount, SalaryCredit
from .provider import Credit, ProviderError

logger = logging.getLogger(__name__)


def _new_reference():
    return f"paysplit-{uuid.uuid4().hex[:20]}"


def open_salary_account(user, provider, id_type, id_number):
    """
    Called once KYC is approved, while the BVN/NIN is still in the session (it is never stored).
    Returns the SalaryAccount, Active or Failed.

    Each attempt has its own reference, saved before the request. On a retry we first ask the provider
    whether the previous attempt actually worked (e.g. our side timed out); only if it did not do we start
    a new attempt with a new reference, so the provider really tries again instead of replaying a refusal.
    """
    account, created = SalaryAccount.objects.get_or_create(
        user=user, defaults={"provider": provider.name, "reference": _new_reference()}
    )
    if account.status == SalaryAccount.ACTIVE:
        return account

    try:
        details = None if created else provider.get_collection_account(account.reference)
        if details is None:
            if not created:
                account.reference = _new_reference()
                account.save(update_fields=["reference", "updated_at"])
            details = provider.create_collection_account(
                account.reference, user.email, user.get_full_name() or user.email, id_type, id_number
            )
    except ProviderError as error:
        account.status = SalaryAccount.FAILED
        account.failure_reason = str(error)[:200]
        account.save(update_fields=["status", "failure_reason", "updated_at"])
        logger.warning("Salary account %s could not be opened: %s", account.reference, error)
        return account

    account.status = SalaryAccount.ACTIVE
    account.failure_reason = ""
    account.bank_name = details.bank_name
    account.bank_code = details.bank_code
    account.account_number = details.account_number
    account.account_name = details.account_name
    account.save()
    return account


def record_credit(salary_account, credit, simulated=False, provider=None, paid_by=None):
    """
    Record one confirmed salary payment in the ledger, once, then split it by the user's rules.
    Returns True if it was new.

    Ledger: External -amount, Salary +amount; and if the user bears a fee, Salary -fee, Provider fees +fee.
    The entries add up to zero, so no money is created or lost.
    """
    if SalaryCredit.objects.filter(provider_credit_id=credit.credit_id).exists():
        return False

    user = salary_account.user
    salary = get_salary_account(user)
    movements = [(get_external_account(), -credit.amount_kobo), (salary, credit.amount_kobo)]
    if credit.fee_kobo:
        movements += [(salary, -credit.fee_kobo), (get_provider_fees_account(), credit.fee_kobo)]

    reference = f"SAL-{credit.credit_id}"
    try:
        with transaction.atomic():
            ledger_transaction = post_transaction(
                reference, f"Salary received from {credit.sender_name or 'employer'}", movements
            )
            SalaryCredit.objects.create(
                salary_account=salary_account,
                provider_credit_id=credit.credit_id,
                amount_kobo=credit.amount_kobo,
                fee_kobo=credit.fee_kobo,
                sender_name=credit.sender_name[:150],
                paid_at=credit.paid_at,
                ledger_transaction=ledger_transaction,
                is_simulated=simulated,
                paid_by=paid_by,
            )
    except IntegrityError:
        # Another request recorded this same payment a moment earlier; nothing more to do
        return False

    # Tell the user, then split it straight away (imported here because these apps depend on payments)
    from notifications.services import salary_received
    from splits.services import split_salary

    saved = SalaryCredit.objects.get(provider_credit_id=credit.credit_id)
    salary_received(saved)
    split_salary(saved, provider=provider)
    return True


def sync_salary_credits(salary_account, provider):
    """
    Reconcile with the provider's record of truth: fetch every confirmed payment into this account and
    record any we have not seen (scope §5 Reconciliation). Returns how many were new.
    """
    if salary_account.status != SalaryAccount.ACTIVE:
        return 0
    new = sum(
        record_credit(salary_account, credit, provider=provider) for credit in provider.list_credits(salary_account.reference)
    )
    salary_account.last_synced_at = timezone.now()
    salary_account.save(update_fields=["last_synced_at", "updated_at"])
    return new


class SandboxOnly(Exception):
    """Simulated payments are refused outside sandbox mode."""


def simulate_salary_credit(salary_account, amount_kobo, sender_name="Sandbox employer", paid_by=None):
    """
    Sandbox only: record a test salary payment, as if the employer had paid into the salary account.

    The payment provider's test mode has no API to fake an incoming bank transfer, so staff use this to
    test and demo the salary flow. It goes through record_credit, exactly like a real payment, and is
    marked as simulated. paid_by is the staff member who paid it from the admin area, if any.
    Returns the SalaryCredit.
    """
    if not settings.PAYMENTS_SANDBOX:
        raise SandboxOnly("Simulated salary payments are only allowed with sandbox (test) keys.")
    if salary_account.status != SalaryAccount.ACTIVE:
        raise ValueError("The salary account is not active.")
    if amount_kobo <= 0:
        raise ValueError("The amount must be more than zero.")

    credit = Credit(
        credit_id=f"SIM-{uuid.uuid4().hex[:20]}",
        amount_kobo=amount_kobo,
        fee_kobo=0,
        sender_name=sender_name,
        paid_at=timezone.now(),
    )
    record_credit(salary_account, credit, simulated=True, paid_by=paid_by)
    return SalaryCredit.objects.get(provider_credit_id=credit.credit_id)


def salary_received_kobo(user):
    """Total confirmed salary paid in, as recorded (shown on the salary account page)."""
    return sum(
        credit.amount_kobo for credit in SalaryCredit.objects.filter(salary_account__user=user)
    )

