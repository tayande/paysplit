import re
from decimal import Decimal, InvalidOperation

from django import forms

from ledger.money import naira_to_kobo
from payments.provider import AccountNotFound, ProviderError

from .models import Beneficiary, Wallet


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


def kobo_to_text(amount_kobo):
    """Kobo back to what goes in a form box: 150000000 becomes "1,500,000" (and 250050 "2,500.50")."""
    naira, kobo = divmod(amount_kobo, 100)
    return f"{naira:,}" if kobo == 0 else f"{naira:,}.{kobo:02d}"


class WalletForm(forms.Form):
    """Create New Wallet, and Edit Wallet when `wallet` is given."""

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
    description = forms.CharField(
        label="Description (optional)",
        max_length=200,
        required=False,
        widget=forms.TextInput(attrs={"placeholder": "e.g For the December trip to Calabar"}),
    )

    def __init__(self, *args, user, wallet=None, **kwargs):
        self.user = user
        self.wallet = wallet
        submitted = args[0] if args else kwargs.get("data")
        if wallet is not None and submitted is None:
            # Editing: start the form with the wallet's current values
            kwargs["initial"] = {
                "name": wallet.name,
                "category": wallet.category,
                "target": kobo_to_text(wallet.target_kobo) if wallet.target_kobo else "",
                "no_target": wallet.target_kobo is None,
                "accent_color": wallet.accent_color,
                "description": wallet.description,
            }
        super().__init__(*args, **kwargs)

    def clean_name(self):
        name = " ".join(self.cleaned_data["name"].split())
        same_name = Wallet.objects.filter(user=self.user, name__iexact=name)
        if self.wallet is not None:
            same_name = same_name.exclude(pk=self.wallet.pk)
        if same_name.exists():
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


class MoveForm(forms.Form):
    """Move to Salary Account: the amount, plus a reference that makes the move happen only once."""

    amount = forms.CharField(
        label="Amount to move (₦)",
        widget=forms.TextInput(attrs={"placeholder": "e.g ₦50,000", "inputmode": "decimal"}),
    )
    # Created on the review step and sent back on confirm; a repeated confirm reuses it
    reference = forms.CharField(required=False, widget=forms.HiddenInput)

    def __init__(self, *args, available_kobo, **kwargs):
        self.available_kobo = available_kobo
        super().__init__(*args, **kwargs)

    def clean_amount(self):
        amount_kobo = parse_naira(self.cleaned_data["amount"])
        if amount_kobo is None:
            raise forms.ValidationError("Enter the amount to move.")
        if amount_kobo > self.available_kobo:
            raise forms.ValidationError("That is more than the wallet's available balance.")
        return amount_kobo

    def clean_reference(self):
        reference = self.cleaned_data["reference"]
        if reference and not re.fullmatch(r"MOV-[0-9A-F]{20}", reference):
            raise forms.ValidationError("This move could not be confirmed. Please start again.")
        return reference


class BeneficiaryForm(forms.Form):
    """
    Add Recipient/Beneficiary. The bank list and the account-name check come from the payment provider.
    The name shown to the user while typing is only a preview: on submit the server checks the account
    again and stores the name the bank returned, so a tampered form cannot save a wrong name.
    """

    bank_code = forms.ChoiceField(label="Bank Name *")
    account_number = forms.CharField(
        label="Account Number (10 Digits)",
        min_length=10,
        max_length=10,
        widget=forms.TextInput(attrs={"placeholder": "e.g 1234567898", "inputmode": "numeric"}),
    )
    category = forms.ChoiceField(label="Select Category", choices=Beneficiary.CATEGORY_CHOICES, initial="family")
    name = forms.CharField(
        label="Beneficiary Name",
        max_length=100,
        required=False,
        widget=forms.TextInput(attrs={"placeholder": "Filled in from the bank; you can change it"}),
    )
    narration = forms.CharField(
        label="Payment Narration / Reference Note (optional)",
        max_length=100,
        required=False,
        widget=forms.TextInput(attrs={"placeholder": "e.g., payment for rent"}),
    )

    def __init__(self, *args, user, provider, **kwargs):
        self.user = user
        self.provider = provider
        super().__init__(*args, **kwargs)
        try:
            self.banks = {bank.code: bank.name for bank in provider.list_banks()}
        except ProviderError:
            self.banks = {}
        self.fields["bank_code"].choices = [("", "e.g Access bank")] + list(self.banks.items())

    def clean_account_number(self):
        number = self.cleaned_data["account_number"].strip()
        if not re.fullmatch(r"\d{10}", number):
            raise forms.ValidationError("Enter the 10-digit account number.")
        return number

    def clean(self):
        cleaned = super().clean()
        bank_code = cleaned.get("bank_code")
        number = cleaned.get("account_number")
        if not bank_code or not number:
            return cleaned

        already_saved = Beneficiary.objects.filter(
            user=self.user, bank_code=bank_code, account_number=number, archived_at__isnull=True
        )
        if already_saved.exists():
            self.add_error("account_number", "You have already saved this account as a beneficiary.")
            return cleaned

        try:
            cleaned["account_name"] = self.provider.resolve_account(bank_code, number)
        except AccountNotFound:
            self.add_error("account_number", "No account matches this bank and account number.")
            return cleaned
        except ProviderError:
            raise forms.ValidationError("We could not check this account right now. Please try again in a moment.")

        cleaned["bank_name"] = self.banks[bank_code]
        cleaned["name"] = " ".join(cleaned.get("name", "").split()) or cleaned["account_name"].title()
        return cleaned


class BeneficiaryEditForm(forms.Form):
    """Edit the details that do not change where money goes. A new bank account means a new beneficiary."""

    name = forms.CharField(label="Beneficiary Name *", max_length=100)
    category = forms.ChoiceField(label="Select Category", choices=Beneficiary.CATEGORY_CHOICES)
    narration = forms.CharField(
        label="Payment Narration / Reference Note (optional)",
        max_length=100,
        required=False,
        widget=forms.TextInput(attrs={"placeholder": "e.g., payment for rent"}),
    )
