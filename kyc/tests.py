import base64
from unittest import mock

from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import User

from .dojah import DojahProvider
from .models import KycVerification
from .provider import IdentityNotFound, SelfieResult, VerificationError, VerificationProvider

TEST_BVN = "22222222222"  # Dojah's sandbox test BVN; never a real person's
SELFIE = "data:image/jpeg;base64," + base64.b64encode(b"\xff\xd8\xff fake jpeg").decode()


class FakeProvider(VerificationProvider):
    """Stands in for Dojah. `selfie` decides what the next selfie check returns."""

    name = "fake"
    selfie = SelfieResult(is_live=True, liveness_score=98, face_matches=True, match_confidence=99)

    def check_identity(self, id_type, number):
        if number == "00000000000":
            raise IdentityNotFound()
        if number == "99999999999":
            raise VerificationError()

    def check_selfie(self, id_type, number, image_base64):
        return FakeProvider.selfie


@mock.patch("kyc.views.provider_for", lambda country: None if country == "GB" else FakeProvider())
class KycFlowTests(TestCase):
    def setUp(self):
        cache.clear()
        FakeProvider.selfie = SelfieResult(True, 98, True, 99)
        self.user = User.objects.create_user(
            email="ada@example.com", password="Str0ng-pass-2026", first_name="Ada", last_name="Obi",
            email_verified_at=timezone.now(), country="NG", phone_number="+2348034567890",
        )
        self.client.force_login(self.user)

    def submit_id(self, number=TEST_BVN, id_type="bvn"):
        return self.client.post(reverse("kyc:identity"), {"region": "ng", "id_type": id_type, "number": number})

    def test_full_flow_approves_and_keeps_only_a_masked_number(self):
        self.assertRedirects(self.submit_id(), reverse("kyc:liveness"))
        self.user.refresh_from_db()
        self.assertEqual(self.user.kyc_status, "in_progress")

        response = self.client.post(reverse("kyc:liveness"), {"selfie": SELFIE})
        self.assertRedirects(response, reverse("kyc:liveness"))
        self.user.refresh_from_db()
        self.assertTrue(self.user.is_kyc_approved)
        verification = KycVerification.objects.get()
        self.assertEqual((verification.status, verification.id_number_masked), ("approved", "*******2222"))
        self.assertNotIn("kyc_id_number", self.client.session)  # the full number is gone
        self.assertContains(self.client.get(reverse("kyc:liveness")), "Identity Approved")

    def test_nin_path(self):
        self.submit_id("70123456789", "nin")
        self.assertEqual(KycVerification.objects.get().id_type, "nin")

    def test_unknown_id_is_refused(self):
        response = self.submit_id("00000000000")
        self.assertContains(response, "could not find this BVN")
        self.assertFalse(KycVerification.objects.exists())

    def test_provider_down_shows_try_again(self):
        self.assertContains(self.submit_id("99999999999"), "temporarily unavailable")

    def test_bad_number_is_refused(self):
        self.assertContains(self.submit_id("12345"), "11-digit BVN")

    def test_identity_checks_are_rate_limited(self):
        for _ in range(5):
            self.submit_id("00000000000")
        self.assertContains(self.submit_id(), "Too many attempts")

    def test_international_is_not_available_yet(self):
        response = self.client.post(reverse("kyc:identity"), {"region": "intl", "id_type": "bvn", "number": ""})
        self.assertContains(response, "International ID verification is not available yet")
        self.user.country = "GB"
        self.user.save()
        self.assertContains(self.submit_id(), "not available yet for your country")

    def test_failed_liveness_asks_to_retry_then_rejects(self):
        self.submit_id()
        FakeProvider.selfie = SelfieResult(is_live=False, liveness_score=10, face_matches=True, match_confidence=99)
        response = self.client.post(reverse("kyc:liveness"), {"selfie": SELFIE})
        self.assertContains(response, "could not confirm a live person")
        self.user.refresh_from_db()
        self.assertEqual(self.user.kyc_status, "action_required")
        for _ in range(4):
            response = self.client.post(reverse("kyc:liveness"), {"selfie": SELFIE})
        self.assertRedirects(response, reverse("kyc:identity"))
        self.user.refresh_from_db()
        self.assertEqual(self.user.kyc_status, "rejected")

    def test_face_mismatch_is_not_approved(self):
        self.submit_id()
        FakeProvider.selfie = SelfieResult(is_live=True, liveness_score=98, face_matches=False, match_confidence=20)
        self.assertContains(self.client.post(reverse("kyc:liveness"), {"selfie": SELFIE}), "did not match the ID photo")
        self.user.refresh_from_db()
        self.assertFalse(self.user.is_kyc_approved)

    def test_liveness_needs_an_identity_first(self):
        self.assertRedirects(self.client.get(reverse("kyc:liveness")), reverse("kyc:identity"))

    def test_bad_photo_is_refused(self):
        self.submit_id()
        response = self.client.post(reverse("kyc:liveness"), {"selfie": "not a photo"})
        self.assertContains(response, "did not receive a clear photo")

    def test_approval_opens_the_salary_account(self):
        from payments.models import SalaryAccount
        from payments.provider import CollectionAccount

        provider = mock.Mock(name="hepaid")
        provider.name = "fake"
        provider.create_collection_account.return_value = CollectionAccount("Wema bank", "035", "4004277846", "Ada Obi")
        with mock.patch("kyc.views.get_payment_provider", return_value=provider):
            self.submit_id()
            self.client.post(reverse("kyc:liveness"), {"selfie": SELFIE})
        account = SalaryAccount.objects.get(user=self.user)
        self.assertEqual((account.status, account.account_number), ("active", "4004277846"))
        args = provider.create_collection_account.call_args.args
        self.assertEqual(args[3:], ("bvn", TEST_BVN))  # the number is used here, then dropped
        self.assertContains(self.client.get(reverse("kyc:liveness")), "Wema bank 4004277846")

    def test_approval_unlocks_moving_money(self):
        self.submit_id()
        self.client.post(reverse("kyc:liveness"), {"selfie": SELFIE})
        self.user.refresh_from_db()
        self.assertTrue(self.user.is_kyc_approved)
        self.assertNotContains(self.client.get(reverse("destinations:list")), "Continue setup")


def fake_response(status, body):
    response = mock.Mock(status_code=status)
    response.json.return_value = body
    return response


@override_settings(DOJAH_APP_ID="app-id", DOJAH_SECRET_KEY="test_sk", DOJAH_BASE_URL="https://sandbox.dojah.io")
class DojahProviderTests(TestCase):
    @mock.patch("kyc.dojah.requests.request")
    def test_identity_found(self, request):
        request.return_value = fake_response(200, {"entity": {"bvn": {"status": True}}})
        DojahProvider().check_identity("bvn", TEST_BVN)
        args, kwargs = request.call_args
        self.assertEqual(args, ("GET", "https://sandbox.dojah.io/api/v1/kyc/bvn"))
        self.assertEqual(kwargs["headers"], {"AppId": "app-id", "Authorization": "test_sk"})

    @mock.patch("kyc.dojah.requests.request")
    def test_identity_not_found(self, request):
        request.return_value = fake_response(400, {"error": "BVN not found"})
        with self.assertRaises(IdentityNotFound):
            DojahProvider().check_identity("bvn", "00000000000")

    @mock.patch("kyc.dojah.requests.request")
    def test_selfie_live_and_matching(self, request):
        request.side_effect = [
            fake_response(200, {"entity": {"liveness": {"liveness_check": True, "liveness_probability": 98}}}),
            fake_response(200, {"entity": {"selfie_verification": {"confidence_value": 99.8, "match": True}}}),
        ]
        result = DojahProvider().check_selfie("nin", "70123456789", "abc")
        self.assertEqual(result, SelfieResult(True, 98, True, 99.8))
        self.assertEqual(request.call_args_list[1].args[1], "https://sandbox.dojah.io/api/v1/kyc/nin/verify")

    @mock.patch("kyc.dojah.requests.request")
    def test_low_liveness_probability_fails(self, request):
        request.side_effect = [
            fake_response(200, {"entity": {"liveness": {"liveness_check": False, "liveness_probability": 0.0146}}}),
            fake_response(200, {"entity": {"selfie_verification": {"confidence_value": 99, "match": True}}}),
        ]
        self.assertFalse(DojahProvider().check_selfie("bvn", TEST_BVN, "abc").is_live)

    @mock.patch("kyc.dojah.requests.request")
    def test_network_failure(self, request):
        import requests

        request.side_effect = requests.Timeout()
        with self.assertRaises(VerificationError):
            DojahProvider().check_identity("bvn", TEST_BVN)

    @override_settings(DOJAH_APP_ID="")
    def test_missing_keys(self):
        with self.assertRaises(VerificationError):
            DojahProvider().check_identity("bvn", TEST_BVN)
