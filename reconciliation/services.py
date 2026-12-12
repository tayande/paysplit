"""
The reconciliation checks, run with the hourly jobs after every payout has been re-checked with HePaid:

1. Payouts waiting too long: a beneficiary payout still pending 24 hours after it was sent.
2. Provider mismatch: HePaid reports a result that contradicts a payout we already finalised
   (e.g. we recorded it as failed and returned the money, but HePaid says it was paid). Raised by
   splits.services.apply_transfer_result when it happens.
3. Ledger balance: in double-entry every transaction's entries add up to zero, so the whole ledger must
   too. Anything else means money was recorded wrongly.

Each problem becomes one open alert (shown to staff, written to the logs; mismatches and ledger
problems are logged as errors, so Sentry emails us too). Alerts close by themselves when the problem
clears, or staff close them with a note.
"""
import logging
from datetime import timedelta

from django.db import IntegrityError, transaction
from django.db.models import Sum
from django.utils import timezone

from ledger.models import LedgerEntry
from ledger.money import format_naira
from splits.models import SplitItem

from .models import ReconciliationAlert

logger = logging.getLogger(__name__)

STUCK_AFTER = timedelta(hours=24)


def raise_alert(kind, reference, details, user=None, amount_kobo=None):
    """Open an alert unless the same problem already has one. Returns the alert, or None if it already existed."""
    try:
        with transaction.atomic():
            alert = ReconciliationAlert.objects.create(
                kind=kind, reference=reference, details=details[:300], user=user, amount_kobo=amount_kobo
            )
    except IntegrityError:
        return None  # already open
    log = logger.warning if kind == ReconciliationAlert.STUCK_PAYOUT else logger.error
    log("Reconciliation alert (%s) %s: %s", alert.get_kind_display(), reference, details)
    return alert


def close_alert(alert, note, by=None):
    alert.resolved_at = timezone.now()
    alert.resolved_by = by
    alert.resolution_note = note[:300]
    alert.save(update_fields=["resolved_at", "resolved_by", "resolution_note"])


def check_stuck_payouts(now=None):
    """Raise an alert for each payout pending for over 24 hours; close the alerts of payouts now settled."""
    cutoff = (now or timezone.now()) - STUCK_AFTER
    stuck = SplitItem.objects.filter(status=SplitItem.PENDING, created_at__lt=cutoff).select_related("execution__user")
    for item in stuck:
        raise_alert(
            ReconciliationAlert.STUCK_PAYOUT, item.reference,
            f"{format_naira(item.amount_kobo)} to {item.destination_name} is still waiting for the bank after 24 hours.",
            user=item.execution.user, amount_kobo=item.amount_kobo,
        )
    settled = SplitItem.objects.filter(reference__in=_open_references(ReconciliationAlert.STUCK_PAYOUT)).exclude(
        status=SplitItem.PENDING
    )
    for item in settled:
        alert = ReconciliationAlert.objects.get(kind=ReconciliationAlert.STUCK_PAYOUT, reference=item.reference, resolved_at__isnull=True)
        close_alert(alert, f"Closed automatically: the payout is now {item.get_status_display().lower()}.")
    return len(stuck)


def check_ledger_balanced():
    """Every ledger transaction must add up to zero. Raise an alert for any that does not."""
    unbalanced = (
        LedgerEntry.objects.values("transaction__reference")
        .annotate(total=Sum("amount_kobo"))
        .exclude(total=0)
    )
    for row in unbalanced:
        raise_alert(
            ReconciliationAlert.LEDGER_UNBALANCED, row["transaction__reference"],
            f"Ledger transaction entries add up to {row['total']} kobo instead of 0.", amount_kobo=row["total"],
        )
    return len(unbalanced)


def run_checks(now=None):
    """The hourly reconciliation checks. Returns how many problems each found."""
    return {"stuck_payouts": check_stuck_payouts(now), "unbalanced_transactions": check_ledger_balanced()}


def open_alerts():
    return ReconciliationAlert.objects.filter(resolved_at__isnull=True).select_related("user")


def _open_references(kind):
    return open_alerts().filter(kind=kind).values_list("reference", flat=True)
