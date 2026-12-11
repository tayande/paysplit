"""
The ledger: the permanent record of every money movement.

Three tables:
- LedgerAccount: a place money can be (a user's salary account, a wallet, the outside world).
- LedgerTransaction: one money movement, e.g. "salary arrived" or "200,000 to the savings wallet".
- LedgerEntry: one line of a transaction: which account, and how much went in (+) or out (-).

Double-entry rule: the entries of every transaction add up to exactly zero,
so money is never created or lost, only moved.
"""
from django.conf import settings
from django.db import models


class LedgerAccount(models.Model):
    EXTERNAL = "external"                      # money outside PaySplit (employers, banks)
    SALARY = "salary"                          # a user's salary account
    WALLET = "wallet"                          # a user's savings wallet
    PAYOUTS_IN_TRANSIT = "payouts_in_transit"  # sent to a beneficiary, waiting for the bank to confirm
    PROVIDER_FEES = "provider_fees"            # fees the payment provider charged

    KIND_CHOICES = [
        (EXTERNAL, "External"),
        (SALARY, "Salary account"),
        (WALLET, "Wallet"),
        (PAYOUTS_IN_TRANSIT, "Payouts in transit"),
        (PROVIDER_FEES, "Provider fees"),
    ]

    kind = models.CharField(max_length=30, choices=KIND_CHOICES)
    name = models.CharField(max_length=100)
    # Empty for the shared system accounts (External, Payouts in transit, Provider fees)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="ledger_accounts",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name


class LedgerTransaction(models.Model):
    # A unique reference, so the same movement can never be recorded twice
    reference = models.CharField(max_length=100, unique=True)
    description = models.CharField(max_length=255)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.reference}: {self.description}"


class LedgerEntry(models.Model):
    transaction = models.ForeignKey(LedgerTransaction, on_delete=models.PROTECT, related_name="entries")
    account = models.ForeignKey(LedgerAccount, on_delete=models.PROTECT, related_name="entries")
    # Positive: money into the account. Negative: money out of it. Always whole kobo.
    amount_kobo = models.BigIntegerField()

    class Meta:
        verbose_name_plural = "ledger entries"

    def save(self, *args, **kwargs):
        # Entries are never changed after they are written; mistakes are fixed with new entries.
        if self.pk is not None:
            raise ValueError("Ledger entries cannot be changed.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("Ledger entries cannot be deleted.")

    def __str__(self):
        return f"{self.account}: {self.amount_kobo} kobo"
