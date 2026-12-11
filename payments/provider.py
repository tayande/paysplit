"""
The payments port: what PaySplit needs from any payment provider.

The rest of the app only talks to `PaymentProvider`, never to a vendor directly,
so changing provider means writing one new adapter (see hepaid.py), nothing else.
Salary accounts, pay-ins, transfers and webhooks are added here as those features are built.
"""
from dataclasses import dataclass


class ProviderError(Exception):
    """The provider could not be reached or gave an unexpected answer. Safe to try again later."""


class AccountNotFound(Exception):
    """The bank says no account matches this bank code and account number."""


@dataclass
class Bank:
    code: str
    name: str


class PaymentProvider:
    def list_banks(self):
        """All banks that can receive transfers, as a list of Bank."""
        raise NotImplementedError

    def resolve_account(self, bank_code, account_number):
        """The account holder's name for a bank account (name enquiry). Raises AccountNotFound."""
        raise NotImplementedError
