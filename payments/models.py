"""
Payment records kept on our side:
- SalaryAccount: the user's dedicated salary collection account at the payment provider (PRD FR-07).
- SalaryCredit: one confirmed incoming payment, linked to its ledger transaction. The provider's
  credit id is unique, so a payment reported twice (webhook and sync, or a webhook retry) is recorded once.
  In sandbox mode staff can also simulate a payment; it is marked is_simulated and shown as such.
- WebhookEvent: each webhook delivery received, by its unique event id (audit, and to ignore repeats).
"""
from django.conf import settings
from django.db import models

from ledger.models import LedgerTransaction


class SalaryAccount(models.Model):
    PENDING = "pending"
    ACTIVE = "active"
    FAILED = "failed"
    STATUS_CHOICES = [(PENDING, "Pending"), (ACTIVE, "Active"), (FAILED, "Failed")]

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="salary_account")
    provider = models.CharField(max_length=30)
    # Our reference for the current attempt at the provider; saved before the request is sent
    reference = models.CharField(max_length=100, unique=True)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=PENDING)
    bank_name = models.CharField(max_length=100, blank=True)
    bank_code = models.CharField(max_length=10, blank=True)
    account_number = models.CharField(max_length=10, blank=True)
    account_name = models.CharField(max_length=150, blank=True)
    failure_reason = models.CharField(max_length=200, blank=True)
    last_synced_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.user} {self.bank_name} {self.account_number} ({self.status})"


class SalaryCredit(models.Model):
    salary_account = models.ForeignKey(SalaryAccount, on_delete=models.PROTECT, related_name="credits")
    provider_credit_id = models.CharField(max_length=100, unique=True)
    amount_kobo = models.BigIntegerField()
    fee_kobo = models.BigIntegerField(default=0)
    sender_name = models.CharField(max_length=150, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    ledger_transaction = models.OneToOneField(LedgerTransaction, on_delete=models.PROTECT, related_name="salary_credit")
    # True for a sandbox test payment created by staff, never for a payment reported by the provider
    is_simulated = models.BooleanField(default=False)
    # The staff member who paid it from the admin area (sandbox only); empty for a real employer payment
    paid_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="salaries_paid"
    )
    recorded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-recorded_at"]

    def __str__(self):
        return f"{self.provider_credit_id}: {self.amount_kobo} kobo"


class WebhookEvent(models.Model):
    provider = models.CharField(max_length=30)
    event_id = models.CharField(max_length=100, unique=True)
    event_type = models.CharField(max_length=60)
    received_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-received_at"]

    def __str__(self):
        return f"{self.provider} {self.event_type} {self.event_id}"
