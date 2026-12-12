"""
Reconciliation alerts (scope §5 "Reconciliation": system state is reconciled against the provider's
record of truth; mismatches are detected and surfaced). Each alert is a problem a person should look at.
"""
from django.conf import settings
from django.db import models


class ReconciliationAlert(models.Model):
    STUCK_PAYOUT = "stuck_payout"
    PROVIDER_MISMATCH = "provider_mismatch"
    LEDGER_UNBALANCED = "ledger_unbalanced"
    KIND_CHOICES = [
        (STUCK_PAYOUT, "Payout waiting too long"),
        (PROVIDER_MISMATCH, "Provider result differs from our records"),
        (LEDGER_UNBALANCED, "Ledger does not balance"),
    ]

    kind = models.CharField(max_length=30, choices=KIND_CHOICES)
    reference = models.CharField(max_length=100)  # the payout or ledger transaction it is about
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    amount_kobo = models.BigIntegerField(null=True, blank=True)
    details = models.CharField(max_length=300)
    created_at = models.DateTimeField(auto_now_add=True)
    # Closed by the hourly check when the problem clears, or by staff with a note
    resolved_at = models.DateTimeField(null=True, blank=True)
    resolved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    resolution_note = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [
            # One open alert per problem, so the hourly check never raises the same one twice
            models.UniqueConstraint(
                fields=["kind", "reference"], condition=models.Q(resolved_at__isnull=True), name="one_open_alert_per_problem"
            ),
        ]

    @property
    def is_open(self):
        return self.resolved_at is None

    def __str__(self):
        return f"{self.get_kind_display()}: {self.reference}"
