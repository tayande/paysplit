"""
HePaid adapter (https://hepaid-docs.tobee.dev/).

Every request sends the secret key as a Bearer token, and every write sends an Idempotency-Key, so a
repeated request returns the first answer instead of acting twice. Network failures and server errors
become ProviderError. Amounts from HePaid are already whole kobo.
"""
import hashlib
import hmac
import json
import time
from datetime import datetime

import requests
from django.conf import settings
from django.core.cache import cache

from .provider import (
    AccountNotFound,
    Bank,
    CollectionAccount,
    Credit,
    InvalidWebhook,
    PaymentProvider,
    ProviderError,
    TransferResult,
    WebhookEvent,
)

TIMEOUT_SECONDS = 15
BANKS_CACHE_KEY = "hepaid:banks:NGN"
BANKS_CACHE_SECONDS = 24 * 60 * 60  # HePaid itself caches the list for a day
WEBHOOK_TOLERANCE_SECONDS = 5 * 60  # HePaid's advice: refuse signatures older than 5 minutes
PAGE_SIZE = 100


class HePaidProvider(PaymentProvider):
    name = "hepaid"

    def __init__(self):
        self.base_url = settings.HEPAID_BASE_URL.rstrip("/")
        self.secret_key = settings.HEPAID_SECRET_KEY

    def _request(self, method, path, params=None, body=None, idempotency_key=None):
        if not self.secret_key:
            raise ProviderError("The payment provider is not configured.")
        headers = {"Authorization": f"Bearer {self.secret_key}"}
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        try:
            response = requests.request(
                method, f"{self.base_url}{path}", params=params, json=body, headers=headers, timeout=TIMEOUT_SECONDS
            )
            payload = response.json()
        except (requests.RequestException, ValueError) as error:
            raise ProviderError("The payment provider could not be reached.") from error
        return response.status_code, payload

    @staticmethod
    def _error_code(payload):
        return (payload.get("error") or {}).get("code", "")

    # ---------- Banks ----------

    def list_banks(self):
        banks = cache.get(BANKS_CACHE_KEY)
        if banks is None:
            status, payload = self._request("GET", "/banks", params={"currency": "NGN"})
            if status != 200 or not payload.get("success"):
                raise ProviderError("The bank list is not available right now.")
            banks = sorted(
                (Bank(code=item["code"], name=item["name"].strip()) for item in payload["data"]),
                key=lambda bank: bank.name.lower(),
            )
            cache.set(BANKS_CACHE_KEY, banks, BANKS_CACHE_SECONDS)
        return banks

    def resolve_account(self, bank_code, account_number):
        status, payload = self._request(
            "GET", "/banks/resolve", params={"currency": "NGN", "bankCode": bank_code, "accountNumber": account_number}
        )
        if status == 200 and payload.get("success"):
            return payload["data"]["accountName"]
        if self._error_code(payload) == "invalid_recipient":
            raise AccountNotFound()
        raise ProviderError("The account could not be checked right now.")

    # ---------- Salary (collection) accounts ----------

    def create_collection_account(self, reference, email, name, id_type, id_number):
        body = {
            "reference": reference,
            "customer": {"email": email, "name": name},
            "accountName": name,
            "identity": {"type": "Bvn" if id_type == "bvn" else "Nin", "number": id_number},
        }
        # The reference doubles as the idempotency key: repeating this request can never open a second
        # account. HePaid replays the stored answer for a repeated key, so each new attempt needs a new reference.
        status, payload = self._request("POST", "/virtual-accounts", body=body, idempotency_key=reference)
        account = self._collection_account(payload) if status in (200, 201) else None
        if account is not None:
            return account
        data = payload.get("data") or {}
        message = (payload.get("error") or {}).get("message") or data.get("failureReason") or "unknown error"
        raise ProviderError(f"The salary account could not be created ({message}).")

    def get_collection_account(self, reference):
        status, payload = self._request("GET", f"/virtual-accounts/{reference}")
        if status == 404:
            return None
        if status != 200:
            raise ProviderError("The salary account could not be checked right now.")
        return self._collection_account(payload)

    @staticmethod
    def _collection_account(payload):
        """The account details from a HePaid answer, or None unless the account is Active."""
        data = payload.get("data") or {}
        if not payload.get("success") or data.get("status") != "Active" or not data.get("accounts"):
            return None
        first = data["accounts"][0]
        return CollectionAccount(
            bank_name=first["bankName"],
            bank_code=first["bankCode"],
            account_number=first["accountNumber"],
            # HePaid's sandbox can shorten the per-bank name, so the full account name is preferred
            account_name=data.get("accountName") or first.get("accountName", ""),
        )

    def list_credits(self, reference):
        credits, page = [], 1
        while True:
            status, payload = self._request(
                "GET", f"/virtual-accounts/{reference}/transactions", params={"page": page, "pageSize": PAGE_SIZE}
            )
            if status != 200 or not payload.get("success"):
                raise ProviderError("Salary payments could not be checked right now.")
            data = payload["data"]
            for item in data["items"]:
                # Only payments the gateway has confirmed count as money received (PRD FR-07)
                if item.get("status") != "Succeeded":
                    continue
                fee = int(item.get("fee") or 0)
                credits.append(
                    Credit(
                        credit_id=item["id"],
                        amount_kobo=int(item["amount"]),
                        fee_kobo=fee if item.get("feeBearer") == "Customer" else 0,
                        sender_name=(item.get("sender") or {}).get("accountName") or "",
                        paid_at=_parse_time(item.get("paidAt")),
                    )
                )
            if page * PAGE_SIZE >= data.get("totalCount", 0):
                return credits
            page += 1

    # ---------- Transfers (payouts to beneficiaries) ----------

    def send_transfer(self, reference, amount_kobo, bank_code, account_number, account_name, narration):
        body = {
            "reference": reference,
            "amount": amount_kobo,
            "currency": "NGN",
            "narration": narration[:100],
            # The name must be exactly what the bank's name enquiry returned, or the bank may refuse it
            "recipient": {"bankCode": bank_code, "accountNumber": account_number, "accountName": account_name},
        }
        # The reference doubles as the idempotency key: sending it again returns the first transfer
        status, payload = self._request("POST", "/transfers", body=body, idempotency_key=reference)
        if status in (200, 201) and payload.get("success"):
            return self._transfer_result(payload["data"])
        if status in (400, 422):
            # HePaid refused the request itself (e.g. invalid recipient), so no transfer exists and no money left.
            # Anything else (timeouts, 5xx, rate limits, our own key problems) is "not sure yet": ProviderError.
            message = (payload.get("error") or {}).get("message") or "refused by the payment provider"
            return TransferResult(TransferResult.FAILED, message[:200])
        raise ProviderError("The transfer could not be sent right now.")

    def get_transfer(self, reference):
        status, payload = self._request("GET", f"/transfers/{reference}")
        if status == 404:
            return None
        if status != 200 or not payload.get("success"):
            raise ProviderError("The transfer could not be checked right now.")
        return self._transfer_result(payload["data"])

    @staticmethod
    def _transfer_result(data):
        """HePaid's statuses: Pending and Processing (still going), Succeeded, Failed, Reversed."""
        statuses = {
            "Succeeded": TransferResult.SUCCEEDED,
            "Failed": TransferResult.FAILED,
            "Reversed": TransferResult.REVERSED,
        }
        return TransferResult(statuses.get(data.get("status"), TransferResult.PENDING), data.get("failureReason") or "")

    # ---------- Webhooks ----------

    def parse_webhook(self, headers, raw_body):
        """
        HePaid signs `{t}.{raw body}` with HMAC-SHA256 using the endpoint's whsec_ secret, and sends
        `HePaid-Signature: t=<unix seconds>,v1=<hex signature>`.
        """
        secret = settings.HEPAID_WEBHOOK_SECRET
        if not secret:
            raise InvalidWebhook("No webhook secret is configured.")
        parts = dict(part.split("=", 1) for part in headers.get("HePaid-Signature", "").split(",") if "=" in part)
        timestamp, signature = parts.get("t", ""), parts.get("v1", "")
        if not timestamp.isdigit() or not signature:
            raise InvalidWebhook("Missing signature.")
        if abs(time.time() - int(timestamp)) > WEBHOOK_TOLERANCE_SECONDS:
            raise InvalidWebhook("Signature is too old.")
        expected = hmac.new(secret.encode(), f"{timestamp}.".encode() + raw_body, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, signature):
            raise InvalidWebhook("Signature does not match.")

        try:
            event = json.loads(raw_body)
        except ValueError as error:
            raise InvalidWebhook("Body is not JSON.") from error
        data = event.get("data") or {}
        account = data.get("virtualAccount") or {}
        transfer = data.get("transfer") or {}
        return WebhookEvent(
            event_id=str(event.get("id", "")),
            event_type=str(event.get("type", "")),
            account_reference=str(account.get("reference", "")),
            transfer_reference=str(transfer.get("reference", "")),
        )


def _parse_time(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
