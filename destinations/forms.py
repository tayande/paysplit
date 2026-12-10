from decimal import Decimal, InvalidOperation

from django import forms

from ledger.money import naira_to_kobo

from .models import Wallet


def parse_naira(text):
    """
    Turn what a person types, e.g. "₦1,500,000" or "1500000.50", into whole kobo.
    Returns None for an empty box; raises ValidationError for anything that is not a valid amount.
    """
    cleaned = (text or "").replace("₦", "").replace(",", "").strip()
    if not cleaned:
        return None
    try:
        if Decimal(cleaned) <= 0:
            raise forms.ValidationError("Enter an amount greater than zero.")
        return naira_to_kobo(cleaned)
    except (InvalidOperation, ValueError):
        raise forms.ValidationError("Enter an amount in naira, e.g. 1,500,000.")


class WalletForm(forms.Form):
    name = forms.CharField(
        label="Wallet Name *",
        max_length=60,
        widget=forms.TextInput(attrs={"placeholder": "e.g Children school fees"}),
    )
    category = forms.ChoiceField(label="Select Category", choices=Wallet.CATEGORY_CHOICES, initial="emergency")
    target = forms.CharField(
        label="Budget Target Amount (₦)",
        required=False,
        widget=forms.TextInput(attrs={"placeholder": "e.g ₦1,500,000", "inputmode": "decimal"}),
    )
    no_target = forms.BooleanField(label="No Targeted Amount", required=False)
    accent_color = forms.ChoiceField(label="Accent Color", choices=Wallet.COLOR_CHOICES, initial="green")

    def __init__(self, *args, user, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)

    def clean_name(self):
        name = " ".join(self.cleaned_data["name"].split())
        if Wallet.objects.filter(user=self.user, name__iexact=name).exists():
            raise forms.ValidationError("You already have a wallet with this name.")
        return name

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("no_target"):
            cleaned["target_kobo"] = None
            return cleaned
        try:
            cleaned["target_kobo"] = parse_naira(cleaned.get("target"))
        except forms.ValidationError as error:
            self.add_error("target", error)
            return cleaned
        if cleaned["target_kobo"] is None:
            self.add_error("target", "Enter a target amount, or tick No Targeted Amount.")
        return cleaned
