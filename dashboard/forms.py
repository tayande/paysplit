from django import forms

from destinations.forms import kobo_to_text, parse_naira


def _ordinal(day):
    """1 -> 1st, 2 -> 2nd, 11 -> 11th, 22 -> 22nd."""
    suffix = "th" if 11 <= day % 100 <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(day % 10, "th")
    return f"{day}{suffix}"


class IncomeForm(forms.Form):
    """Setup step 1, "Salary Income Source" (PRD FR-08): who pays, how much, and on which day."""

    employer = forms.CharField(label="Employer", max_length=100)
    salary = forms.CharField(label="Monthly Salary Amount", max_length=20)
    payday_day = forms.TypedChoiceField(
        label="Expected Payday Day of Month", coerce=int, choices=[(d, _ordinal(d)) for d in range(1, 32)], initial=28
    )

    def __init__(self, *args, user, **kwargs):
        if user.employer and not (args and args[0]):
            kwargs["initial"] = {
                "employer": user.employer,
                "salary": kobo_to_text(user.expected_salary_kobo) if user.expected_salary_kobo else "",
                "payday_day": user.payday_day or 28,
            }
        super().__init__(*args, **kwargs)

    def clean_employer(self):
        return " ".join(self.cleaned_data["employer"].split())

    def clean_salary(self):
        amount = parse_naira(self.cleaned_data["salary"])
        if amount is None:
            raise forms.ValidationError("Enter your monthly salary.")
        return amount
