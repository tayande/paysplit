from django import forms

from accounts.forms import ProfileBasicsForm
from destinations.forms import parse_naira


class PaySalaryForm(forms.Form):
    amount = forms.CharField(label="Salary amount (₦)", max_length=20)

    def clean_amount(self):
        amount = parse_naira(self.cleaned_data["amount"])
        if not amount:
            raise forms.ValidationError("Enter the salary amount.")
        return amount


class StaffProfileForm(ProfileBasicsForm):
    """Admin settings (PRD FR-33): first name, last name and phone number (checked like the user side)."""

    first_name = forms.CharField(label="First name", max_length=150)
    last_name = forms.CharField(label="Last name", max_length=150)
    field_order = ["first_name", "last_name", "country", "phone_number"]
