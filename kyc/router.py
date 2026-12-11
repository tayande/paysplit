"""
Region router (scope 3.1, Appendix B): picks the verification provider for a user's country.
Only the Nigeria path (BVN/NIN with Dojah) is built; other countries get None, and the page says
international verification is not available yet.
"""
from .dojah import DojahProvider


def provider_for(country):
    if country in ("", "NG"):
        return DojahProvider()
    return None
