import re

from django import forms


class IdentityForm(forms.Form):
    """Select Verification Region (PRD FR-04): Nigeria with BVN or NIN; international is not built yet."""

    region = forms.ChoiceField(choices=[("ng", "Nigeria Identity"), ("intl", "International ID")], initial="ng")
    id_type = forms.ChoiceField(choices=[("bvn", "Bank Verification Number (BVN)"), ("nin", "National ID (NIN)")], initial="bvn")
    number = forms.CharField(max_length=11, required=False)

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("region") == "intl":
            raise forms.ValidationError(
                "International ID verification is not available yet. PaySplit currently verifies Nigerian BVN or NIN."
            )
        number = (cleaned.get("number") or "").strip()
        label = "BVN" if cleaned.get("id_type") == "bvn" else "NIN"
        if not re.fullmatch(r"\d{11}", number):
            self.add_error("number", f"Enter your 11-digit {label}.")
        cleaned["number"] = number
        return cleaned
