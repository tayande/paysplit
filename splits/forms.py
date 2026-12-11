"""Create Split Rule / Edit Split Rule (Figma "Modal" on the Split Rules page)."""
from decimal import Decimal, InvalidOperation

from django import forms

from destinations.forms import kobo_to_text, parse_naira
from destinations.models import Beneficiary, Wallet
from destinations.services import wallet_balance
from ledger.money import format_naira

from .models import SplitRule
from .services import active_percent_total

PRIORITY_CHOICES = [(n, str(n)) for n in range(1, 11)]


class SplitRuleForm(forms.Form):
    name = forms.CharField(label="Rule Name *", max_length=60)
    priority = forms.TypedChoiceField(label="Priority", choices=PRIORITY_CHOICES, coerce=int, initial=10)
    destination_type = forms.ChoiceField(
        label="Destination Type *", choices=[("wallet", "Move to Wallet"), ("beneficiary", "Send to Beneficiary")],
        initial="wallet",
    )
    wallet = forms.ModelChoiceField(label="Select Wallet *", queryset=Wallet.objects.none(), required=False)
    beneficiary = forms.ModelChoiceField(
        label="Select Beneficiary *", queryset=Beneficiary.objects.none(), required=False
    )
    amount_type = forms.ChoiceField(
        label="Allocation Method & Value *", choices=SplitRule.AMOUNT_TYPE_CHOICES, initial=SplitRule.FIXED
    )
    value = forms.CharField(label="Value", max_length=20)

    def __init__(self, *args, user, rule=None, **kwargs):
        self.user = user
        self.rule = rule
        submitted = args[0] if args else kwargs.get("data")
        if rule is not None and submitted is None:
            # Editing: start with the rule's current values
            kwargs["initial"] = {
                "name": rule.name,
                "priority": rule.priority,
                "destination_type": "wallet" if rule.is_wallet_rule else "beneficiary",
                "wallet": rule.wallet_id,
                "beneficiary": rule.beneficiary_id,
                "amount_type": rule.amount_type,
                "value": kobo_to_text(rule.fixed_kobo) if rule.amount_type == SplitRule.FIXED else f"{rule.percent.normalize():f}",
            }
        super().__init__(*args, **kwargs)
        # Only this user's own wallets and (not removed) beneficiaries can be chosen
        self.fields["wallet"].queryset = Wallet.objects.filter(user=user)
        self.fields["beneficiary"].queryset = Beneficiary.objects.filter(user=user, archived_at__isnull=True)
        # What the dropdowns show, as in the design: "Rent & Housing (current bal: ₦0.00)"
        self.wallet_options = [
            (wallet.pk, f"{wallet.name} (current bal: {format_naira(wallet_balance(wallet))})")
            for wallet in self.fields["wallet"].queryset
        ]
        self.beneficiary_options = [
            (b.pk, f"{b.name} ({b.bank_name} {b.masked_account_number})") for b in self.fields["beneficiary"].queryset
        ]

    def clean_name(self):
        return " ".join(self.cleaned_data["name"].split())

    def clean(self):
        data = super().clean()
        destination_type = data.get("destination_type")

        # The chosen destination, and only one rule per destination
        field = "wallet" if destination_type == "wallet" else "beneficiary"
        destination = data.get(field)
        if destination_type and destination is None:
            self.add_error(field, f"Choose a {field}.")
        elif destination is not None:
            others = SplitRule.objects.filter(user=self.user, **{field: destination})
            if self.rule is not None:
                others = others.exclude(pk=self.rule.pk)
            if others.exists():
                self.add_error(field, f"{destination.name} already has a split rule. Edit that rule instead.")

        # The value: naira for a fixed amount, a percentage between 0 and 100 otherwise
        amount_type, value = data.get("amount_type"), data.get("value", "")
        data["fixed_kobo"] = data["percent"] = None
        if amount_type == SplitRule.FIXED:
            try:
                data["fixed_kobo"] = parse_naira(value)
            except forms.ValidationError as error:
                self.add_error("value", error)
        elif amount_type == SplitRule.PERCENTAGE:
            data["percent"] = self._parse_percent(value)
        return data

    def _parse_percent(self, value):
        try:
            percent = Decimal(value.replace("%", "").strip())
        except InvalidOperation:
            self.add_error("value", "Enter a percentage, e.g. 15 or 12.5.")
            return None
        if not Decimal("0") < percent <= Decimal("100") or percent != percent.quantize(Decimal("0.01")):
            self.add_error("value", "Enter a percentage above 0 and up to 100, with at most 2 decimal places.")
            return None
        return percent

    def check_percent_total(self, status):
        """
        An active rule set can never promise more than 100% of the salary. Called by the view once it
        knows whether the rule will be active. Returns False (with an error) if the total would pass 100%.
        """
        percent = self.cleaned_data.get("percent")
        if status != SplitRule.ACTIVE or percent is None:
            return True
        total = active_percent_total(self.user, exclude=self.rule) + percent
        if total > 100:
            self.add_error("value", f"Your active percentage rules would add up to {total.normalize():f}%. The total cannot pass 100%.")
            return False
        return True
