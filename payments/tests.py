from unittest import mock

from django.core.cache import cache
from django.test import TestCase, override_settings

from .hepaid import HePaidProvider
from .provider import AccountNotFound, ProviderError


def fake_response(status, body):
    response = mock.Mock(status_code=status)
    response.json.return_value = body
    return response


@override_settings(HEPAID_SECRET_KEY="hp_test_sk_example", HEPAID_BASE_URL="https://hepaid.example/v1")
class HePaidProviderTests(TestCase):
    def setUp(self):
        cache.clear()

    @mock.patch("payments.hepaid.requests.get")
    def test_banks_are_sorted_and_cached(self, get):
        get.return_value = fake_response(200, {"success": True, "data": [
            {"code": "058", "name": "GTBank ", "logoUrl": None}, {"code": "011", "name": "Access", "logoUrl": None}]})
        provider = HePaidProvider()
        self.assertEqual([b.name for b in provider.list_banks()], ["Access", "GTBank"])
        provider.list_banks()
        self.assertEqual(get.call_count, 1)  # the second call came from the cache
        self.assertEqual(get.call_args.kwargs["headers"], {"Authorization": "Bearer hp_test_sk_example"})

    @mock.patch("payments.hepaid.requests.get")
    def test_resolve_account(self, get):
        get.return_value = fake_response(200, {"success": True, "data": {"accountName": "ADA OBI"}})
        self.assertEqual(HePaidProvider().resolve_account("011", "1234567890"), "ADA OBI")

    @mock.patch("payments.hepaid.requests.get")
    def test_unknown_account(self, get):
        get.return_value = fake_response(422, {"success": False, "error": {"code": "invalid_recipient"}})
        with self.assertRaises(AccountNotFound):
            HePaidProvider().resolve_account("011", "0000000000")

    @mock.patch("payments.hepaid.requests.get")
    def test_network_failure_becomes_provider_error(self, get):
        import requests

        get.side_effect = requests.ConnectionError()
        with self.assertRaises(ProviderError):
            HePaidProvider().resolve_account("011", "1234567890")

    @override_settings(HEPAID_SECRET_KEY="")
    def test_missing_key(self):
        with self.assertRaises(ProviderError):
            HePaidProvider().list_banks()
