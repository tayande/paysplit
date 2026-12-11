"""
Splits: how a user's salary is divided.

- SplitRule: "send this much to this destination". A destination is either one of the user's wallets or
  one of their beneficiaries. The amount is a fixed sum or a percentage of the salary.
- SplitExecution: one run of the rules for one salary payment. A salary payment can be split only once.
- SplitItem: one line of a run: which destination, how much, and what happened to it.
"""
from django.conf import settings
from django.db import models

from destinations.models import Beneficiary, Wallet
from ledger.money import format_naira, percent_of
from payments.models import SalaryCredit


class SplitRule(models.Model):
    FIXED = "fixed"
    PERCENTAGE = "percentage"
    AMOUNT_TYPE_CHOICES = [(FIXED, "Fixed amount"), (PERCENTAGE, "Percentage")]

    DRAFT = "draft"
    ACTIVE = "active"
    PAUSED = "paused"
    STATUS_CHOICES = [(DRAFT, "Draft"), (ACTIVE, "Active"), (PAUSED, "Paused")]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="split_rules")
    name = models.CharField(max_length=60)  # e.g. "Mother's Monthly Allowance"
    # Exactly one of these two is set: the rule pays a wallet or a beneficiary
    wallet = models.ForeignKey(Wallet, on_delete=models.PROTECT, null=True, blank=True, related_name="split_rules")
    beneficiary = models.ForeignKey(
        Beneficiary, on_delete=models.PROTECT, null=True, blank=True, related_name="split_rules"
    )
    amount_type = models.CharField(max_length=10, choices=AMOUNT_TYPE_CHOICES)
    fixed_kobo = models.BigIntegerField(null=True, blank=True)  # for a fixed amount, in whole kobo
    percent = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)  # e.g. 12.50
    priority = models.PositiveSmallIntegerField()  # 1 is paid first, 10 last
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=DRAFT)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        # The order the engine pays rules in: lowest priority number first; on a tie, the older rule first
        ordering = ["priority", "created_at", "id"]
        constraints = [
            # One rule per destination
            models.UniqueConstraint(fields=["user", "wallet"], name="one_rule_per_wallet"),
            models.UniqueConstraint(fields=["user", "beneficiary"], name="one_rule_per_beneficiary"),
        ]

    @property
    def destination(self):
        return self.wallet or self.beneficiary

    @property
    def is_wallet_rule(self):
        return self.wallet_id is not None

    def amount_for(self, salary_kobo):
        """How much this rule takes from a salary. Percentages are of the full salary, rounded down."""
        if self.amount_type == self.FIXED:
            return self.fixed_kobo
        return percent_of(salary_kobo, self.percent)

    @property
    def method_display(self):
        """The Method column: "₦50,000" or "15%"."""
        if self.amount_type == self.FIXED:
            return format_naira(self.fixed_kobo).removesuffix(".00")
        return f"{self.percent.normalize():f}%"

    def __str__(self):
        return f"{self.name} (priority {self.priority}, {self.status})"


class SplitExecution(models.Model):
    PENDING = "pending"
    SUCCESSFUL = "successful"
    PARTIAL = "partially_completed"
    FAILED = "failed"
    STATUS_CHOICES = [
        (PENDING, "Pending"),
        (SUCCESSFUL, "Successful"),
        (PARTIAL, "Partially Completed"),
        (FAILED, "Failed"),
    ]

    AUTOMATIC = "automatic"
    RUN_NOW = "run_now"
    TRIGGER_CHOICES = [(AUTOMATIC, "Automatic"), (RUN_NOW, "Run Now")]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="split_executions")
    # OneToOne: a salary payment can never be split twice
    salary_credit = models.OneToOneField(SalaryCredit, on_delete=models.PROTECT, related_name="split_execution")
    salary_kobo = models.BigIntegerField()
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=PENDING)
    trigger = models.CharField(max_length=10, choices=TRIGGER_CHOICES)
    created_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Split of {self.salary_credit} ({self.status})"


class SplitItem(models.Model):
    PENDING = "pending"        # a payout sent to the bank, waiting for its answer
    SUCCESSFUL = "successful"
    FAILED = "failed"          # the payout failed; the money went back to the salary account
    SKIPPED = "skipped"        # not paid, e.g. not enough money left in the salary
    STATUS_CHOICES = [(PENDING, "Pending"), (SUCCESSFUL, "Successful"), (FAILED, "Failed"), (SKIPPED, "Skipped")]

    execution = models.ForeignKey(SplitExecution, on_delete=models.PROTECT, related_name="items")
    # The rule may be edited or deleted later, so what was paid is copied onto the item
    rule = models.ForeignKey(SplitRule, on_delete=models.SET_NULL, null=True, blank=True, related_name="items")
    wallet = models.ForeignKey(Wallet, on_delete=models.PROTECT, null=True, blank=True)
    beneficiary = models.ForeignKey(Beneficiary, on_delete=models.PROTECT, null=True, blank=True)
    destination_name = models.CharField(max_length=100)
    priority = models.PositiveSmallIntegerField()
    amount_kobo = models.BigIntegerField()
    status = models.CharField(max_length=10, choices=STATUS_CHOICES)
    reason = models.CharField(max_length=200, blank=True)  # why it was skipped or failed
    # Fixed per run and rule: the ledger reference and the provider's transfer reference (so never paid twice)
    reference = models.CharField(max_length=100, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["priority", "id"]

    def __str__(self):
        return f"{self.reference}: {self.destination_name} {self.amount_kobo} kobo ({self.status})"
