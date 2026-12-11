"""
The payments port: what PaySplit needs from any payment provider (scope Appendix B).

The rest of the app only talks to `PaymentProvider`, never to a vendor directly,
so changing provider means writing one new adapter (see hepaid.py), nothing else.
"""
from dataclasses import dataclass
from datetime import datetime


class ProviderError(Exception):
    """The provider could not be reached or gave an unexpected answer. Safe to try again later."""


class AccountNotFound(Exception):
    """The bank says no account matches this bank code and account number."""


class InvalidWebhook(Exception):
    """A webhook whose signature or timestamp does not check out. It is ignored."""


@dataclass
class Bank:
    code: str
    name: str


@dataclass
class CollectionAccount:
    """A dedicated account the provider opened for one user (our salary account)."""

    bank_name: str
    bank_code: str
    account_number: str
    account_name: str


@dataclass
class Credit:
    """One confirmed payment into a collection account. Amounts are whole kobo."""

    credit_id: str
    amount_kobo: int
    fee_kobo: int  # the part of the fee the account holder pays (0 if the business pays it)
    sender_name: str
    paid_at: datetime | None


@dataclass
class WebhookEvent:
    event_id: str
    event_type: str
    account_reference: str  # which collection account it is about, if any


class PaymentProvider:
    name = ""

    def list_banks(self):
        """All banks that can receive transfers, as a list of Bank."""
        raise NotImplementedError

    def resolve_account(self, bank_code, account_number):
        """The account holder's name for a bank account (name enquiry). Raises AccountNotFound."""
        raise NotImplementedError

    def create_collection_account(self, reference, email, name, id_type, id_number):
        """Open (or, for the same reference, return) a dedicated account. Returns CollectionAccount."""
        raise NotImplementedError

    def get_collection_account(self, reference):
        """The account with this reference if it is active, else None (failed, closed or never created)."""
        raise NotImplementedError

    def list_credits(self, reference):
        """Every confirmed payment into the account with this reference, as a list of Credit."""
        raise NotImplementedError

    def parse_webhook(self, headers, raw_body):
        """Check the signature and return a WebhookEvent. Raises InvalidWebhook."""
        raise NotImplementedError
