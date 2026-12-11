import hashlib
import hmac
import json
import time
from unittest import mock

from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from ledger.services import balance_of, get_external_account, get_provider_fees_account, get_salary_account

from . import services
from .hepaid import HePaidProvider
from .models import SalaryAccount, SalaryCredit, WebhookEvent
from .provider import AccountNotFound, CollectionAccount, Credit, PaymentProvider, ProviderError


def fake_response(status, body):
    response = mock.Mock(status_code=status)
    response.json.return_value = body
    return response


@override_settings(HEPAID_SECRET_KEY="hp_test_sk_example", HEPAID_BASE_URL="https://hepaid.example/v1")
class HePaidProviderTests(TestCase):
    def setUp(self):
        cache.clear()

    @mock.patch("payments.hepaid.requests.request")
    def test_banks_are_sorted_and_cached(self, get):
        get.return_value = fake_response(200, {"success": True, "data": [
            {"code": "058", "name": "GTBank ", "logoUrl": None}, {"code": "011", "name": "Access", "logoUrl": None}]})
        provider = HePaidProvider()
        self.assertEqual([b.name for b in provider.list_banks()], ["Access", "GTBank"])
        provider.list_banks()
        self.assertEqual(get.call_count, 1)  # the second call came from the cache
        self.assertEqual(get.call_args.kwargs["headers"], {"Authorization": "Bearer hp_test_sk_example"})

    @mock.patch("payments.hepaid.requests.request")
    def test_resolve_account(self, get):
        get.return_value = fake_response(200, {"success": True, "data": {"accountName": "ADA OBI"}})
        self.assertEqual(HePaidProvider().resolve_account("011", "1234567890"), "ADA OBI")

    @mock.patch("payments.hepaid.requests.request")
    def test_unknown_account(self, get):
        get.return_value = fake_response(422, {"success": False, "error": {"code": "invalid_recipient"}})
        with self.assertRaises(AccountNotFound):
            HePaidProvider().resolve_account("011", "0000000000")

    @mock.patch("payments.hepaid.requests.request")
    def test_network_failure_becomes_provider_error(self, get):
        import requests

        get.side_effect = requests.ConnectionError()
        with self.assertRaises(ProviderError):
            HePaidProvider().resolve_account("011", "1234567890")

    @override_settings(HEPAID_SECRET_KEY="")
    def test_missing_key(self):
        with self.assertRaises(ProviderError):
            HePaidProvider().list_banks()


# ---------- Salary account, credits and webhooks ----------



WEBHOOK_SECRET = "whsec_test_secret"


class FakeSalaryProvider(PaymentProvider):
    """Stands in for HePaid. `credits` is what the 'bank' reports for every account."""

    name = "fake"
    fail_create = False
    credits = []
    active_references = set()  # accounts that exist at the 'provider'
    create_calls = []

    def create_collection_account(self, reference, email, name, id_type, id_number):
        FakeSalaryProvider.create_calls.append(reference)
        if FakeSalaryProvider.fail_create:
            raise ProviderError("gateway_unavailable")
        FakeSalaryProvider.active_references.add(reference)
        return CollectionAccount("Wema bank", "035", "4004277846", name)

    def get_collection_account(self, reference):
        if reference in FakeSalaryProvider.active_references:
            return CollectionAccount("Wema bank", "035", "4004277846", "Ada Obi")
        return None

    def list_credits(self, reference):
        return list(FakeSalaryProvider.credits)

    def parse_webhook(self, headers, raw_body):
        return HePaidProvider.parse_webhook(self, headers, raw_body)


def make_user(email="ada@example.com"):
    return User.objects.create_user(
        email=email, password="Str0ng-pass-2026", first_name="Ada", last_name="Obi",
        email_verified_at=timezone.now(), kyc_status=User.KYC_APPROVED,
    )


def signed(body, secret=WEBHOOK_SECRET, timestamp=None):
    raw = json.dumps(body).encode()
    t = str(int(timestamp or time.time()))
    signature = hmac.new(secret.encode(), f"{t}.".encode() + raw, hashlib.sha256).hexdigest()
    return raw, {"HTTP_HEPAID_SIGNATURE": f"t={t},v1={signature}"}


class SalaryAccountTests(TestCase):
    def setUp(self):
        FakeSalaryProvider.fail_create = False
        FakeSalaryProvider.credits = []
        FakeSalaryProvider.active_references = set()
        FakeSalaryProvider.create_calls = []
        self.user = make_user()
        self.provider = FakeSalaryProvider()

    def test_open_account(self):
        account = services.open_salary_account(self.user, self.provider, "bvn", "22222222222")
        self.assertEqual((account.status, account.bank_name, account.account_number), ("active", "Wema bank", "4004277846"))

    def test_retry_after_a_refusal_is_a_new_attempt(self):
        FakeSalaryProvider.fail_create = True
        first = services.open_salary_account(self.user, self.provider, "bvn", "22222222222")
        first_reference = first.reference
        self.assertEqual(first.status, "failed")
        FakeSalaryProvider.fail_create = False
        second = services.open_salary_account(self.user, self.provider, "bvn", "22222222222")
        # A new reference, so the provider really tries again instead of replaying the stored refusal
        self.assertEqual(second.status, "active")
        self.assertNotEqual(second.reference, first_reference)
        self.assertEqual(SalaryAccount.objects.count(), 1)

    def test_retry_keeps_an_earlier_attempt_that_actually_worked(self):
        # Our side saw an error (e.g. a timeout) but the provider did open the account
        account = SalaryAccount.objects.create(user=self.user, provider="fake", reference="paysplit-earlier", status="failed")
        FakeSalaryProvider.active_references = {"paysplit-earlier"}
        account = services.open_salary_account(self.user, self.provider, "bvn", "22222222222")
        self.assertEqual((account.status, account.reference), ("active", "paysplit-earlier"))
        self.assertEqual(FakeSalaryProvider.create_calls, [])  # no second account requested

    def test_credit_is_recorded_once_with_balanced_ledger(self):
        account = services.open_salary_account(self.user, self.provider, "bvn", "22222222222")
        credit = Credit("cr_1", 60000000, 0, "TALENT NATION", None)
        self.assertTrue(services.record_credit(account, credit))
        self.assertFalse(services.record_credit(account, credit))  # webhook retry or a second sync
        self.assertEqual(balance_of(get_salary_account(self.user)), 60000000)
        self.assertEqual(balance_of(get_external_account()), -60000000)
        self.assertEqual(SalaryCredit.objects.count(), 1)

    def test_fee_paid_by_the_user_goes_to_provider_fees(self):
        account = services.open_salary_account(self.user, self.provider, "bvn", "22222222222")
        services.record_credit(account, Credit("cr_2", 10000000, 5000, "ACME", None))
        self.assertEqual(balance_of(get_salary_account(self.user)), 9995000)
        self.assertEqual(balance_of(get_provider_fees_account()), 5000)

    def test_sync_records_only_new_credits(self):
        account = services.open_salary_account(self.user, self.provider, "bvn", "22222222222")
        FakeSalaryProvider.credits = [Credit("cr_a", 1000, 0, "", None)]
        self.assertEqual(services.sync_salary_credits(account, self.provider), 1)
        FakeSalaryProvider.credits.append(Credit("cr_b", 2000, 0, "", None))
        self.assertEqual(services.sync_salary_credits(account, self.provider), 1)
        self.assertEqual(balance_of(get_salary_account(self.user)), 3000)


class SimulatedSalaryTests(TestCase):
    def setUp(self):
        FakeSalaryProvider.fail_create = False
        self.user = make_user()
        self.account = services.open_salary_account(self.user, FakeSalaryProvider(), "bvn", "22222222222")

    @override_settings(PAYMENTS_SANDBOX=True)
    def test_simulated_salary_goes_through_the_ledger_and_is_marked(self):
        credit = services.simulate_salary_credit(self.account, 25000000)
        self.assertTrue(credit.is_simulated)
        self.assertTrue(credit.ledger_transaction.reference.startswith("SAL-SIM-"))
        self.assertEqual(balance_of(get_salary_account(self.user)), 25000000)
        self.assertEqual(balance_of(get_external_account()), -25000000)

    @override_settings(PAYMENTS_SANDBOX=False)
    def test_refused_with_live_keys(self):
        with self.assertRaises(services.SandboxOnly):
            services.simulate_salary_credit(self.account, 25000000)
        self.assertEqual(SalaryCredit.objects.count(), 0)

    @override_settings(PAYMENTS_SANDBOX=True)
    def test_refused_for_zero_or_inactive_account(self):
        with self.assertRaises(ValueError):
            services.simulate_salary_credit(self.account, 0)
        self.account.status = SalaryAccount.FAILED
        with self.assertRaises(ValueError):
            services.simulate_salary_credit(self.account, 100)


@override_settings(HEPAID_WEBHOOK_SECRET=WEBHOOK_SECRET)
@mock.patch("payments.views.get_provider", FakeSalaryProvider)
class WebhookTests(TestCase):
    def setUp(self):
        FakeSalaryProvider.fail_create = False
        self.user = make_user()
        self.account = services.open_salary_account(self.user, FakeSalaryProvider(), "bvn", "22222222222")
        FakeSalaryProvider.credits = [Credit("cr_w", 50000000, 0, "TALENT NATION", None)]
        self.url = reverse("payments:hepaid_webhook")
        self.event = {"id": "evt_1", "type": "virtual_account.credited",
                      "data": {"virtualAccount": {"reference": self.account.reference}, "transaction": {"id": "cr_w"}}}

    def post(self, raw, headers):
        return self.client.post(self.url, raw, content_type="application/json", **headers)

    def test_signed_credit_event_records_the_salary_once(self):
        raw, headers = signed(self.event)
        self.assertEqual(self.post(raw, headers).status_code, 200)
        raw, headers = signed(self.event)  # HePaid retries the same event
        self.assertEqual(self.post(raw, headers).json()["duplicate"], True)
        self.assertEqual(balance_of(get_salary_account(self.user)), 50000000)
        self.assertEqual(WebhookEvent.objects.count(), 1)

    def test_wrong_signature_is_rejected(self):
        raw, headers = signed(self.event, secret="whsec_wrong")
        self.assertEqual(self.post(raw, headers).status_code, 400)
        self.assertEqual(SalaryCredit.objects.count(), 0)

    def test_old_signature_is_rejected(self):
        raw, headers = signed(self.event, timestamp=time.time() - 3600)
        self.assertEqual(self.post(raw, headers).status_code, 400)

    def test_tampered_body_is_rejected(self):
        raw, headers = signed(self.event)
        self.assertEqual(self.post(raw.replace(b"evt_1", b"evt_2"), headers).status_code, 400)

    def test_missing_signature_is_rejected(self):
        self.assertEqual(self.client.post(self.url, b"{}", content_type="application/json").status_code, 400)


@mock.patch("payments.views.get_provider", FakeSalaryProvider)
class SalaryPageTests(TestCase):
    def setUp(self):
        FakeSalaryProvider.fail_create = False
        FakeSalaryProvider.credits = []
        self.user = make_user()
        self.client.force_login(self.user)

    def test_page_shows_account_details(self):
        services.open_salary_account(self.user, FakeSalaryProvider(), "bvn", "22222222222")
        response = self.client.get(reverse("payments:salary_account"))
        self.assertContains(response, "4004277846")
        self.assertContains(response, "Check for new payments")

    def test_check_for_new_payments(self):
        services.open_salary_account(self.user, FakeSalaryProvider(), "bvn", "22222222222")
        FakeSalaryProvider.credits = [Credit("cr_p", 25000000, 0, "TALENT NATION", None)]
        response = self.client.post(reverse("payments:sync"), follow=True)
        self.assertContains(response, "1 new payment recorded")
        self.assertContains(response, "₦250,000")

    def test_retry_needs_the_same_verified_number(self):
        from kyc.models import KycVerification

        KycVerification.objects.create(user=self.user, provider="fake", id_type="bvn", id_number_masked="*******2222", status="approved")
        FakeSalaryProvider.fail_create = True
        services.open_salary_account(self.user, FakeSalaryProvider(), "bvn", "22222222222")
        FakeSalaryProvider.fail_create = False
        self.client.post(reverse("payments:retry"), {"number": "11111111111"})
        self.assertEqual(SalaryAccount.objects.get().status, "failed")
        self.client.post(reverse("payments:retry"), {"number": "22222222222"})
        self.assertEqual(SalaryAccount.objects.get().status, "active")

    def test_approved_user_without_an_account_can_create_one(self):
        from kyc.models import KycVerification

        KycVerification.objects.create(user=self.user, provider="fake", id_type="bvn", id_number_masked="*******2222", status="approved")
        self.assertContains(self.client.get(reverse("payments:salary_account")), "Create salary account")
        self.client.post(reverse("payments:retry"), {"number": "22222222222"})
        self.assertEqual(SalaryAccount.objects.get(user=self.user).status, "active")

@override_settings(HEPAID_SECRET_KEY="hp_test_sk_example", HEPAID_BASE_URL="https://hepaid.example/v1")
class HePaidSalaryAdapterTests(TestCase):
    @mock.patch("payments.hepaid.requests.request")
    def test_create_account_sends_identity_and_idempotency_key(self, request):
        request.return_value = fake_response(200, {"success": True, "data": {
            "status": "Active", "accountName": "Ada Obi", "accounts": [{"bankCode": "035", "bankName": "Wema bank", "accountNumber": "4004277846", "accountName": "Ada"}]}})
        account = HePaidProvider().create_collection_account("paysplit-abc", "ada@example.com", "Ada Obi", "nin", "70123456789")
        self.assertEqual((account.account_number, account.account_name), ("4004277846", "Ada Obi"))
        kwargs = request.call_args.kwargs
        self.assertEqual(kwargs["headers"]["Idempotency-Key"], "paysplit-abc")
        self.assertEqual(kwargs["json"]["identity"], {"type": "Nin", "number": "70123456789"})

    @mock.patch("payments.hepaid.requests.request")
    def test_create_account_answered_but_failed(self, request):
        request.return_value = fake_response(200, {"success": True, "data": {"status": "Failed", "failureReason": "gateway refused", "accounts": []}})
        with self.assertRaises(ProviderError):
            HePaidProvider().create_collection_account("ref", "a@b.c", "A", "bvn", "22222222222")

    @mock.patch("payments.hepaid.requests.request")
    def test_get_account(self, request):
        request.return_value = fake_response(200, {"success": True, "data": {
            "status": "Active", "accountName": "Ada Obi", "accounts": [{"bankCode": "035", "bankName": "Wema bank", "accountNumber": "4004277846"}]}})
        self.assertEqual(HePaidProvider().get_collection_account("ref").account_number, "4004277846")
        request.return_value = fake_response(404, {"success": False, "error": {"code": "not_found"}})
        self.assertIsNone(HePaidProvider().get_collection_account("ref"))

    @mock.patch("payments.hepaid.requests.request")
    def test_create_account_refused(self, request):
        request.return_value = fake_response(422, {"success": False, "error": {"code": "identity_required", "message": "needs BVN"}})
        with self.assertRaises(ProviderError):
            HePaidProvider().create_collection_account("ref", "a@b.c", "A", "bvn", "22222222222")

    @mock.patch("payments.hepaid.requests.request")
    def test_list_credits_keeps_only_confirmed_and_reads_every_page(self, request):
        def item(credit_id, status, fee_bearer=None):
            return {"id": credit_id, "status": status, "amount": 1000, "fee": 10, "feeBearer": fee_bearer,
                    "sender": {"accountName": "ACME"}, "paidAt": "2026-12-11T09:00:00Z"}

        request.side_effect = [
            fake_response(200, {"success": True, "data": {"items": [item("a", "Succeeded"), item("b", "Pending")], "totalCount": 150}}),
            fake_response(200, {"success": True, "data": {"items": [item("c", "Succeeded", "Customer")], "totalCount": 150}}),
        ]
        credits = HePaidProvider().list_credits("paysplit-abc")
        self.assertEqual([(c.credit_id, c.fee_kobo) for c in credits], [("a", 0), ("c", 10)])
        self.assertEqual(request.call_count, 2)

