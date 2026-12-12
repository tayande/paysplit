"""The audit log records sign-ins, rule changes, verification results and disbursements (scope §6)."""
from django.contrib import admin
from django.test import RequestFactory, TestCase
from django.urls import reverse

from kyc import services as kyc_services
from kyc.tests import TEST_BVN, FakeProvider
from payments.provider import TransferResult
from splits.models import SplitRule
from splits.tests import SplitTestCase

from .models import AuditLog


def actions():
    return list(AuditLog.objects.order_by("id").values_list("action", flat=True))


class SignInAuditTests(SplitTestCase):
    def test_successful_and_failed_sign_ins(self):
        self.client.post(reverse("accounts:login"), {"email": "ada@example.com", "password": "wrong"})
        self.client.post(reverse("accounts:login"), {"email": "ada@example.com", "password": "Str0ng-pass-2026"})
        self.assertEqual(actions(), [AuditLog.LOGIN_FAILED, AuditLog.LOGIN])
        failed, ok = AuditLog.objects.order_by("id")
        self.assertIsNone(failed.actor)
        self.assertEqual(failed.details, "ada@example.com")
        self.assertEqual(ok.actor, self.user)
        self.assertEqual(ok.ip_address, "127.0.0.1")


class RuleAuditTests(SplitTestCase):
    def test_create_edit_pause_activate_delete(self):
        self.client.force_login(self.user)
        data = {"name": "Rent", "priority": "1", "destination_type": "wallet", "wallet": self.rent.pk,
                "amount_type": "fixed", "value": "30,000", "action": "activate"}
        self.client.post(reverse("splits:rule_create"), data)
        rule = SplitRule.objects.get()
        self.client.post(reverse("splits:rule_edit", args=[rule.pk]), dict(data, value="35,000"))
        self.client.post(reverse("splits:rule_toggle", args=[rule.pk]))
        self.client.post(reverse("splits:rule_toggle", args=[rule.pk]))
        self.client.post(reverse("splits:rule_delete", args=[rule.pk]))
        self.assertEqual(actions(), [AuditLog.RULE_CREATED, AuditLog.RULE_UPDATED, AuditLog.RULE_PAUSED,
                                     AuditLog.RULE_ACTIVATED, AuditLog.RULE_DELETED])
        self.assertTrue(all(entry.actor == self.user for entry in AuditLog.objects.all()))


class VerificationAuditTests(SplitTestCase):
    def test_each_verification_result_is_recorded_with_the_masked_id(self):
        verification = kyc_services.start_identity_check(self.user, FakeProvider(), "bvn", TEST_BVN)
        kyc_services.submit_selfie(verification, FakeProvider(), TEST_BVN, "selfie")
        entries = AuditLog.objects.filter(action=AuditLog.VERIFICATION).order_by("id")
        self.assertEqual([e.details for e in entries], ["BVN *******2222: In progress", "BVN *******2222: Approved"])
        self.assertNotIn(TEST_BVN, " ".join(e.details for e in entries))  # never the full number


class DisbursementAuditTests(SplitTestCase):
    def test_payout_and_split_result_are_recorded(self):
        self.rule(self.mum, 1, fixed=25_000_00)
        self.receive_salary()
        self.assertIn(AuditLog.PAYOUT_PAID, actions())
        self.assertIn(AuditLog.SPLIT_FINISHED, actions())
        entry = AuditLog.objects.get(action=AuditLog.PAYOUT_PAID)
        self.assertIsNone(entry.actor)  # done by the system
        self.assertEqual(entry.target_user, self.user)

    def test_failed_payout_is_recorded(self):
        self.provider.answer = TransferResult.FAILED
        self.rule(self.mum, 1, fixed=25_000_00)
        self.receive_salary()
        self.assertIn("Account closed", AuditLog.objects.get(action=AuditLog.PAYOUT_FAILED).details)


class ReadOnlyAdminTests(TestCase):
    def test_nobody_can_add_change_or_delete_entries(self):
        model_admin = admin.site._registry[AuditLog]
        request = RequestFactory().get("/")
        self.assertFalse(model_admin.has_add_permission(request))
        self.assertFalse(model_admin.has_change_permission(request))
        self.assertFalse(model_admin.has_delete_permission(request))
