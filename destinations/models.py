"""
Destinations: the places a user's salary can be split to.

- Wallet: an internal savings pot inside PaySplit. Its money lives in its own ledger account,
  so its balance is always calculated from the ledger, never stored here.
- Beneficiary: an external person or business with a real bank account (the design calls it Recipient).
"""
from django.conf import settings
from django.db import models

from ledger.models import LedgerAccount


class ActiveWalletManager(models.Manager):
    """Wallet.objects: only wallets the user has not removed. Wallet.all_objects includes removed ones."""

    def get_queryset(self):
        return super().get_queryset().filter(archived_at__isnull=True)


class Wallet(models.Model):
    # The PRD's list (FR-09); Figma's "Vacation" is the PRD's "Travel"
    CATEGORY_CHOICES = [
        ("savings", "Savings"),
        ("emergency", "Emergency"),
        ("rent", "Rent"),
        ("bills", "Bills"),
        ("education", "Education"),
        ("travel", "Travel"),
        ("investment", "Investment"),
        ("other", "Other"),
    ]
    COLOR_CHOICES = [
        ("green", "Green"),
        ("orange", "Orange"),
        ("purple", "Purple"),
    ]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="wallets")
    name = models.CharField(max_length=60)
    category = models.CharField(max_length=20, choices=CATEGORY_CHOICES, default="savings")
    accent_color = models.CharField(max_length=10, choices=COLOR_CHOICES, default="green")
    description = models.CharField(max_length=200, blank=True)
    # Optional goal in whole kobo. Informational only: it never locks money in the wallet.
    target_kobo = models.BigIntegerField(null=True, blank=True)
    # The ledger account that holds this wallet's money
    ledger_account = models.OneToOneField(LedgerAccount, on_delete=models.PROTECT, related_name="wallet")
    created_at = models.DateTimeField(auto_now_add=True)
    # Set when the user removes the wallet. It is hidden, but its ledger history stays (PRD 10).
    archived_at = models.DateTimeField(null=True, blank=True)

    objects = ActiveWalletManager()
    all_objects = models.Manager()

    class Meta:
        ordering = ["created_at"]
        base_manager_name = "all_objects"  # links from old splits and receipts still find a removed wallet

    def __str__(self):
        return self.name


class Beneficiary(models.Model):
    # The PRD's list (FR-12)
    CATEGORY_CHOICES = [
        ("family", "Family"),
        ("personal", "Personal"),
        ("rent", "Rent"),
        ("utilities", "Utilities"),
        ("education", "Education"),
        ("bills", "Bills"),
        ("other", "Other"),
    ]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="beneficiaries")
    # The name the user sees; defaults to the account name the bank returned
    name = models.CharField(max_length=100)
    bank_code = models.CharField(max_length=10)
    bank_name = models.CharField(max_length=100)
    account_number = models.CharField(max_length=10)
    # The account holder's name exactly as the bank returned it from the lookup
    account_name = models.CharField(max_length=150)
    category = models.CharField(max_length=20, choices=CATEGORY_CHOICES, default="family")
    narration = models.CharField(max_length=100, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    # Deleting a beneficiary only archives it: it disappears from lists, but past transfers keep their history
    archived_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["created_at"]
        verbose_name_plural = "beneficiaries"

    @property
    def masked_account_number(self):
        """Only the last 4 digits are ever shown, e.g. *****4857."""
        return "*****" + self.account_number[-4:]

    def __str__(self):
        return f"{self.name} ({self.bank_name} {self.masked_account_number})"
