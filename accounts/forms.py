import phonenumbers
from django import forms
from django.contrib.auth.forms import PasswordResetForm, SetPasswordForm
from django.contrib.auth.forms import UserChangeForm, UserCreationForm
from django.contrib.auth.password_validation import password_validators_help_text_html, validate_password
from django.core.exceptions import ValidationError

from .models import User


# ---------- Admin forms ----------

class PaySplitUserCreationForm(UserCreationForm):
    class Meta:
        model = User
        fields = ("email", "first_name", "last_name")


class PaySplitUserChangeForm(UserChangeForm):
    class Meta:
        model = User
        fields = "__all__"


# ---------- Public forms ----------

class SignUpForm(forms.Form):
    first_name = forms.CharField(
        label="First Name",
        max_length=150,
        widget=forms.TextInput(attrs={"placeholder": "Enter first name", "autocomplete": "given-name"}),
    )
    last_name = forms.CharField(
        label="Last Name",
        max_length=150,
        widget=forms.TextInput(attrs={"placeholder": "Enter last name", "autocomplete": "family-name"}),
    )
    email = forms.EmailField(
        label="Email",
        widget=forms.EmailInput(attrs={"placeholder": "Enter your email", "autocomplete": "email"}),
    )
    password1 = forms.CharField(
        label="Password",
        strip=False,
        # PRD 6.1: "Password requirements must be displayed and enforced" - the same rules the validators check
        help_text=password_validators_help_text_html(),
        widget=forms.PasswordInput(attrs={"placeholder": "Create a password", "autocomplete": "new-password"}),
    )
    password2 = forms.CharField(
        label="Confirm password",
        strip=False,
        widget=forms.PasswordInput(attrs={"placeholder": "Repeat your password", "autocomplete": "new-password"}),
    )

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        if User.objects.filter(email=email).exists():
            raise ValidationError("An account with this email already exists. Sign in instead.")
        return email

    def clean(self):
        cleaned = super().clean()
        password1 = cleaned.get("password1")
        password2 = cleaned.get("password2")
        if password1 and password2 and password1 != password2:
            self.add_error("password2", "The two passwords do not match.")
        if password1:
            candidate = User(
                email=cleaned.get("email", ""),
                first_name=cleaned.get("first_name", ""),
                last_name=cleaned.get("last_name", ""),
            )
            try:
                validate_password(password1, user=candidate)
            except ValidationError as error:
                self.add_error("password1", error)
        return cleaned

    def save(self):
        return User.objects.create_user(
            email=self.cleaned_data["email"],
            password=self.cleaned_data["password1"],
            first_name=self.cleaned_data["first_name"].strip(),
            last_name=self.cleaned_data["last_name"].strip(),
        )


class LoginForm(forms.Form):
    email = forms.EmailField(
        label="Email",
        widget=forms.EmailInput(attrs={"placeholder": "Enter your email", "autocomplete": "email"}),
    )
    password = forms.CharField(
        label="Password",
        strip=False,
        widget=forms.PasswordInput(attrs={"placeholder": "Enter your password", "autocomplete": "current-password"}),
    )
    remember = forms.BooleanField(label="Remember for 30 days", required=False)

# ---------- Onboarding ----------

# Countries offered on Profile Basics, with their dialling codes. Nigeria uses the BVN/NIN path;
# the others use the international identity path (PRD 6.1, FR-03, FR-04).
SUPPORTED_COUNTRIES = [
    ("NG", "Nigeria", "+234"),
    ("GH", "Ghana", "+233"),
    ("KE", "Kenya", "+254"),
    ("ZA", "South Africa", "+27"),
    ("GB", "United Kingdom", "+44"),
    ("US", "United States", "+1"),
    ("CA", "Canada", "+1"),
]
DIAL_CODES = {code: dial for code, _, dial in SUPPORTED_COUNTRIES}


class ProfileBasicsForm(forms.Form):
    """Profile Basics (PRD FR-03): country and a phone number that is valid for that country."""

    country = forms.ChoiceField(label="Country", choices=[(code, name) for code, name, _ in SUPPORTED_COUNTRIES])
    phone_number = forms.CharField(
        label="Mobile Phone Number",
        max_length=20,
        widget=forms.TextInput(attrs={"placeholder": "803 456 7890", "inputmode": "tel", "autocomplete": "tel-national"}),
    )

    def clean(self):
        cleaned = super().clean()
        country = cleaned.get("country")
        typed = cleaned.get("phone_number", "")
        if not country or not typed:
            return cleaned
        try:
            number = phonenumbers.parse(typed, country)
        except phonenumbers.NumberParseException:
            number = None
        valid = (
            number is not None
            and phonenumbers.is_valid_number(number)
            and phonenumbers.region_code_for_number(number) == country
        )
        if not valid:
            self.add_error("phone_number", "Enter a valid mobile number for the country you selected.")
            return cleaned
        # Stored in one standard format, e.g. +2348034567890
        cleaned["phone_number"] = phonenumbers.format_number(number, phonenumbers.PhoneNumberFormat.E164)
        return cleaned


class CustomerPasswordResetForm(PasswordResetForm):
    """Forgot password for customers. Staff accounts reset theirs on the staff side (PRD FR-29)."""

    def get_users(self, email):
        return (user for user in super().get_users(email) if not user.is_staff)


class AlertingSetPasswordForm(SetPasswordForm):
    """The "choose a new password" step of a reset. After saving, the user gets a password-changed alert."""

    def save(self, commit=True):
        from notifications.services import password_changed

        user = super().save(commit)
        password_changed(user)
        return user
