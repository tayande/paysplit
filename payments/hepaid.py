"""
HePaid adapter (https://hepaid-docs.tobee.dev/).

Every request sends the secret key as a Bearer token. Network failures and server errors become
ProviderError, so callers can show "try again" instead of crashing; a 422 invalid_recipient on a
lookup means the account does not exist.
"""
import requests
from django.conf import settings
from django.core.cache import cache

from .provider import AccountNotFound, Bank, PaymentProvider, ProviderError

TIMEOUT_SECONDS = 15
BANKS_CACHE_KEY = "hepaid:banks:NGN"
BANKS_CACHE_SECONDS = 24 * 60 * 60  # HePaid itself caches the list for a day


class HePaidProvider(PaymentProvider):
    def __init__(self):
        self.base_url = settings.HEPAID_BASE_URL.rstrip("/")
        self.secret_key = settings.HEPAID_SECRET_KEY

    def _get(self, path, params):
        if not self.secret_key:
            raise ProviderError("The payment provider is not configured.")
        try:
            response = requests.get(
                f"{self.base_url}{path}",
                params=params,
                headers={"Authorization": f"Bearer {self.secret_key}"},
                timeout=TIMEOUT_SECONDS,
            )
            body = response.json()
        except (requests.RequestException, ValueError) as error:
            raise ProviderError("The payment provider could not be reached.") from error
        return response.status_code, body

    def list_banks(self):
        banks = cache.get(BANKS_CACHE_KEY)
        if banks is None:
            status, body = self._get("/banks", {"currency": "NGN"})
            if status != 200 or not body.get("success"):
                raise ProviderError("The bank list is not available right now.")
            banks = sorted(
                (Bank(code=item["code"], name=item["name"].strip()) for item in body["data"]),
                key=lambda bank: bank.name.lower(),
            )
            cache.set(BANKS_CACHE_KEY, banks, BANKS_CACHE_SECONDS)
        return banks

    def resolve_account(self, bank_code, account_number):
        status, body = self._get(
            "/banks/resolve", {"currency": "NGN", "bankCode": bank_code, "accountNumber": account_number}
        )
        if status == 200 and body.get("success"):
            return body["data"]["accountName"]
        error_code = (body.get("error") or {}).get("code")
        if error_code == "invalid_recipient":
            raise AccountNotFound()
        raise ProviderError("The account could not be checked right now.")
