from django import template

from ledger.money import format_naira

register = template.Library()


@register.filter
def naira(amount_kobo):
    """Kobo to naira for display: 22000000 shows as ₦220,000 and 22000050 as ₦220,000.50."""
    if amount_kobo is None:
        return ""
    text = format_naira(int(amount_kobo))
    return text[:-3] if text.endswith(".00") else text
