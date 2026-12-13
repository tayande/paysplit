"""Profile & Settings (PRD FR-24, FR-25) and data export (scope §6)."""
import json

from django.core import mail
from django.urls import reverse

from audit.models import AuditLog
from kyc import services as kyc_services
from kyc.tests import TEST_BVN, FakeProvider
from notifications.models import Notification
from splits.models import SplitRule
from splits.tests import SplitTestCase

from . import services

PASSWORD = "Str0ng-pass-2026"
URL = reverse("profiles:profile")


class ProfilePageTests(SplitTestCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.user)

    def test_page_shows_account_status_and_salary_account(self):
        response = self.client.get(URL)
        self.assertContains(response, "4004277846")  # salary account number, with copy
        self.assertContains(response, services.account_id(self.user))
        self.assertContains(response, "Verified")
        self.assertContains(response, "Savings")  # wallets summary

    def test_view_profile_in_the_top_bar_links_here(self):
        self.assertContains(self.client.get(reverse("transactions:list")), f'href="{URL}"')

    def test_unverified_user_sees_next_step_and_can_change_name(self):
        self.user.kyc_status = "not_started"
        self.user.save()
        self.assertContains(self.client.get(URL), "Continue verification")
        self.client.post(URL, {"section": "personal", "first_name": "Adaeze", "last_name": "Obi",
                               "country": "NG", "phone_number": "803 456 7890"})
        self.user.refresh_from_db()
        self.assertEqual(self.user.first_name, "Adaeze")
        self.assertEqual(self.user.phone_number, "+2348034567890")
        self.assertTrue(AuditLog.objects.filter(action=AuditLog.PROFILE_UPDATED, actor=self.user).exists())

    def test_verified_names_are_locked_but_phone_can_change(self):
        self.client.post(URL, {"section": "personal", "first_name": "Someone", "last_name": "Else",
                               "country": "NG", "phone_number": "803 456 7890"})
        self.user.refresh_from_db()
        self.assertEqual((self.user.first_name, self.user.last_name), ("Ada", "Obi"))  # must match the BVN/NIN
        self.assertEqual(self.user.phone_number, "+2348034567890")

    def test_salary_income_source_can_be_changed(self):
        response = self.client.post(URL, {"section": "income", "employer": "Talent Nation", "salary": "850,000",
                                          "payday_day": "25"})
        self.assertRedirects(response, URL)
        self.user.refresh_from_db()
        self.assertEqual((self.user.employer, self.user.expected_salary_kobo, self.user.payday_day),
                         ("Talent Nation", 850_000_00, 25))
        self.assertTrue(AuditLog.objects.filter(action=AuditLog.SALARY_SOURCE_UPDATED).exists())

    def test_invalid_section_shows_errors_and_saves_nothing(self):
        response = self.client.post(URL, {"section": "income", "employer": "", "salary": "", "payday_day": "25"})
        self.assertEqual(response.status_code, 400)
        self.user.refresh_from_db()
        self.assertEqual(self.user.employer, "")

    def test_change_password_needs_the_current_one_and_records_the_date(self):
        self.client.post(URL, {"section": "password", "old_password": "wrong",
                               "new_password1": "N3w-strong-pass-2026", "new_password2": "N3w-strong-pass-2026"})
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(PASSWORD))
        before = self.user.password_changed_at
        self.client.post(URL, {"section": "password", "old_password": PASSWORD,
                               "new_password1": "N3w-strong-pass-2026", "new_password2": "N3w-strong-pass-2026"})
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("N3w-strong-pass-2026"))
        self.assertGreater(self.user.password_changed_at, before)
        self.assertEqual(self.client.get(URL).status_code, 200)  # still signed in
        self.assertTrue(AuditLog.objects.filter(action=AuditLog.PASSWORD_CHANGED).exists())


class NotificationPreferenceTests(SplitTestCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.user)

    def switch_off_salary_and_receipt_emails(self):
        self.client.post(URL, {"section": "preferences", "email_reminders": "on", "email_monthly_summary": "on"})
        self.user.refresh_from_db()

    def test_optional_emails_can_be_switched_off_but_in_app_stays(self):
        self.switch_off_salary_and_receipt_emails()
        self.assertFalse(self.user.email_salary_received)
        self.assertFalse(self.user.email_receipts)
        self.assertTrue(self.user.email_reminders)
        self.rule(self.savings, 1, fixed=10_000_00)
        with self.captureOnCommitCallbacks(execute=True):
            self.receive_salary()
        self.assertEqual(len(mail.outbox), 0)  # no salary-received, receipt or split-completed email
        kinds = set(Notification.objects.filter(user=self.user).values_list("kind", flat=True))
        self.assertTrue({Notification.SALARY_RECEIVED, Notification.DISBURSEMENT_RECEIPT} <= kinds)  # still in the app
        self.assertEqual(self.savings.ledger_account.entries.count(), 1)  # the money moved all the same
        self.assertTrue(AuditLog.objects.filter(action=AuditLog.PREFERENCES_UPDATED).exists())

    def test_mandatory_notices_are_always_emailed(self):
        self.switch_off_salary_and_receipt_emails()
        from payments.provider import TransferResult
        self.provider.answer = TransferResult.FAILED
        self.rule(self.mum, 1, fixed=10_000_00)
        with self.captureOnCommitCallbacks(execute=True):
            self.receive_salary()
        subjects = [m.subject for m in mail.outbox]
        self.assertTrue(any("failed" in s for s in subjects), subjects)


class NewNotificationTests(SplitTestCase):
    def test_a_receipt_for_each_successful_disbursement(self):
        self.rule(self.savings, 1, fixed=10_000_00)
        self.rule(self.mum, 2, fixed=20_000_00)
        self.receive_salary()
        receipts = Notification.objects.filter(user=self.user, kind=Notification.DISBURSEMENT_RECEIPT)
        self.assertEqual(receipts.count(), 2)  # the wallet straight away, the beneficiary once the bank confirmed
        self.assertTrue(all(r.link.startswith("/transactions/SPL-") for r in receipts))

    def test_verification_result_is_notified_without_the_full_number(self):
        self.user.kyc_status = "not_started"
        self.user.save()
        verification = kyc_services.start_identity_check(self.user, FakeProvider(), "bvn", TEST_BVN)
        kyc_services.submit_selfie(verification, FakeProvider(), TEST_BVN, "selfie")
        note = Notification.objects.get(user=self.user, kind=Notification.VERIFICATION_RESULT)
        self.assertEqual(note.title, "Identity verified")
        self.assertNotIn(TEST_BVN, note.body)


class CloseAccountTests(SplitTestCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.user)

    def test_cannot_close_while_money_is_left(self):
        self.receive_salary()
        self.assertIn("salary account", services.close_block_reason(self.user))
        self.client.post(reverse("profiles:close"), {"password": PASSWORD})
        self.user.refresh_from_db()
        self.assertTrue(self.user.is_active)

    def test_wrong_password_does_not_close(self):
        self.client.post(reverse("profiles:close"), {"password": "wrong"})
        self.user.refresh_from_db()
        self.assertTrue(self.user.is_active)

    def test_closing_pauses_rules_signs_out_and_keeps_records(self):
        rule = self.rule(self.savings, 1, fixed=10_000_00)
        response = self.client.post(reverse("profiles:close"), {"password": PASSWORD})
        self.assertRedirects(response, reverse("accounts:login"), fetch_redirect_response=False)
        self.user.refresh_from_db()
        rule.refresh_from_db()
        self.assertFalse(self.user.is_active)
        self.assertIsNotNone(self.user.closed_at)
        self.assertEqual(rule.status, SplitRule.PAUSED)
        self.assertTrue(type(self.user).objects.filter(pk=self.user.pk).exists())  # nothing deleted
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertTrue(AuditLog.objects.filter(action=AuditLog.ACCOUNT_CLOSED, target_user=self.user).exists())
        # A closed account can no longer sign in
        self.client.post(reverse("accounts:login"), {"email": "ada@example.com", "password": PASSWORD})
        self.assertNotIn("_auth_user_id", self.client.session)


class DataExportTests(SplitTestCase):
    def setUp(self):
        super().setUp()
        self.rule(self.savings, 1, fixed=10_000_00)
        self.rule(self.mum, 2, fixed=20_000_00)
        self.receive_salary()
        self.client.force_login(self.user)

    def download(self):
        response = self.client.get(reverse("profiles:export"))
        self.assertEqual(response.status_code, 200)
        return response, json.loads(response.content)

    def test_downloads_the_users_own_data_as_a_file(self):
        response, data = self.download()
        self.assertIn('attachment; filename="paysplit-my-data-', response["Content-Disposition"])
        self.assertEqual(response["Cache-Control"], "no-store")
        self.assertEqual(data["profile"]["email"], "ada@example.com")
        self.assertEqual(data["salary_account"]["account_number"], "4004277846")
        self.assertEqual({w["name"] for w in data["wallets"]}, {"Savings", "Rent"})
        self.assertEqual(len(data["split_rules"]), 2)
        self.assertEqual(len(data["split_history"]), 1)
        self.assertTrue(data["transactions"])
        self.assertTrue(data["notifications"])
        self.assertTrue(AuditLog.objects.filter(action=AuditLog.DATA_EXPORTED, actor=self.user).exists())

    def test_no_secrets_and_beneficiary_numbers_masked(self):
        response, data = self.download()
        text = response.content.decode()
        self.assertNotIn(self.mum.account_number, text)  # someone else's full account number
        self.assertEqual(data["beneficiaries"][0]["account_number"], self.mum.masked_account_number)
        self.assertNotIn(self.user.password, text)  # not even the password hash
        self.assertNotIn("password\"", text.replace("password_last_changed", ""))

    def test_only_the_signed_in_users_data(self):
        from accounts.models import User

        other = User.objects.create_user(email="bola@example.com", password=PASSWORD, first_name="Bola", last_name="Ade")
        self.client.force_login(other)
        response, data = self.download()
        self.assertEqual(data["profile"]["email"], "bola@example.com")
        self.assertEqual(data["wallets"], [])
        self.assertNotIn("ada@example.com", response.content.decode())

    def test_needs_sign_in(self):
        self.client.logout()
        self.assertEqual(self.client.get(reverse("profiles:export")).status_code, 302)

    def test_button_is_on_the_profile_page(self):
        self.assertContains(self.client.get(URL), reverse("profiles:export"))
