"""The forms on the Profile & Settings page (PRD FR-24, FR-25). Each section is saved on its own."""
from django import forms

from accounts.forms import ProfileBasicsForm


class PersonalForm(ProfileBasicsForm):
    """
    Personal details: name, country and phone number. Once identity verification is approved the names
    are locked (disabled fields keep their saved value), because they must match the verified BVN/NIN.
    """

    first_name = forms.CharField(label="First name", max_length=150)
    last_name = forms.CharField(label="Last name", max_length=150)
    field_order = ["first_name", "last_name", "country", "phone_number"]

    def __init__(self, *args, lock_names=False, **kwargs):
        super().__init__(*args, **kwargs)
        if lock_names:
            self.fields["first_name"].disabled = True
            self.fields["last_name"].disabled = True


class PreferencesForm(forms.Form):
    """Optional emails (PRD FR-24). Mandatory notices are not here because they cannot be switched off."""

    email_salary_received = forms.BooleanField(required=False, label="Salary received")
    email_receipts = forms.BooleanField(required=False, label="Disbursement receipts and split completed")
    email_reminders = forms.BooleanField(required=False, label="Upcoming split reminder (2 days before payday)")
    email_monthly_summary = forms.BooleanField(required=False, label="Monthly split summary")


class CloseAccountForm(forms.Form):
    """Closing the account is confirmed with the password (PRD FR-25: sensitive changes need authentication)."""

    password = forms.CharField(label="Your password", widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}))

    def __init__(self, *args, user, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)

    def clean_password(self):
        password = self.cleaned_data["password"]
        if not self.user.check_password(password):
            raise forms.ValidationError("That password is not correct.")
        return password
