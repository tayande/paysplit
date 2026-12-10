"""
Helpers for handling money safely.

All money in PaySplit is stored as a whole number of kobo (1 naira = 100 kobo).
Whole numbers are exact; decimal floats are not (0.1 + 0.2 is 0.30000000000000004 in Python).
"""
from decimal import Decimal, ROUND_DOWN


def naira_to_kobo(naira_text):
    """
    Convert a naira amount written as text, e.g. "600000.00" from Squad, into kobo.

    Decimal is used instead of float because Decimal keeps the exact digits.
    """
    naira = Decimal(str(naira_text))
    kobo = naira * 100
    if kobo != kobo.to_integral_value():
        raise ValueError(f"{naira_text} has more than two decimal places.")
    return int(kobo)


def percent_of(amount_kobo, percent):
    """
    Return `percent` % of `amount_kobo`, rounded DOWN to a whole kobo.

    Rounding down means the parts of a split can never add up to more than the salary.
    Example: 10% of 33,333 kobo is 3,333.3, which becomes 3,333 kobo.
    """
    exact = Decimal(amount_kobo) * Decimal(str(percent)) / 100
    return int(exact.to_integral_value(rounding=ROUND_DOWN))


def format_naira(amount_kobo):
    """Show kobo as naira for people, e.g. 60000050 becomes "₦600,000.50"."""
    sign = "-" if amount_kobo < 0 else ""
    naira, kobo = divmod(abs(amount_kobo), 100)
    return f"{sign}₦{naira:,}.{kobo:02d}"
