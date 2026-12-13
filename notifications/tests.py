from datetime import date, timedelta
from unittest import mock

from django.core import mail
from django.test import TestCase, override_settings

from splits.models import SplitRule
from splits.tests import SplitTestCase
from payments.provider import TransferResult

from . import services
from .models import Notification


class EventTests(SplitTestCase):
    def test_salary_received_and_split_completed(self):
        self.rule(self.savings, 1, fixed=10_000_00)
        with self.captureOnCommitCallbacks(execute=True):
            self.receive_salary()
        kinds = list(Notification.objects.order_by("id").values_list("kind", flat=True))
        self.assertEqual(kinds, [Notification.SALARY_RECEIVED, Notification.DISBURSEMENT_RECEIPT,
                                 Notification.SPLIT_COMPLETED])
        self.assertEqual(len(mail.outbox), 3)
        self.assertIn("₦100,000.00", mail.outbox[0].body)
        self.assertEqual(mail.outbox[0].to, ["ada@example.com"])

    def test_split_problem_and_failed_payout(self):
        self.provider.answer = TransferResult.FAILED
        self.rule(self.mum, 1, fixed=25_000_00)
        self.receive_salary()
        kinds = set(Notification.objects.values_list("kind", flat=True))
        self.assertIn(Notification.PAYOUT_FAILED, kinds)
        self.assertIn(Notification.SPLIT_PROBLEM, kinds)

    def test_pending_payout_notifies_only_when_finished(self):
        self.provider.answer = TransferResult.PENDING
        self.rule(self.mum, 1, fixed=25_000_00)
        self.receive_salary()
        self.assertFalse(Notification.objects.filter(kind=Notification.SPLIT_COMPLETED).exists())
        from splits.models import SplitItem
        from splits.services import check_pending_payouts

        self.provider.transfers[SplitItem.objects.get().reference] = TransferResult(TransferResult.SUCCEEDED)
        check_pending_payouts(self.provider)
        check_pending_payouts(self.provider)
        self.assertEqual(Notification.objects.filter(kind=Notification.SPLIT_COMPLETED).count(), 1)


class ScheduledTests(SplitTestCase):
    def test_next_payday_handles_short_months(self):
        self.user.payday_day = 31
        self.assertEqual(services.next_payday(self.user, date(2026, 6, 10)), date(2026, 6, 30))
        self.assertEqual(services.next_payday(self.user, date(2026, 12, 31)), date(2026, 12, 31))
        self.user.payday_day = 5
        self.assertEqual(services.next_payday(self.user, date(2026, 12, 20)), date(2027, 1, 5))

    def test_reminder_two_days_before_payday_sent_once(self):
        self.user.payday_day = 28
        self.user.save()
        self.rule(self.savings, 1, fixed=10_000_00)
        self.assertEqual(services.send_upcoming_reminders(date(2026, 12, 25)), 0)  # three days before
        self.assertEqual(services.send_upcoming_reminders(date(2026, 12, 26)), 1)
        self.assertEqual(services.send_upcoming_reminders(date(2026, 12, 26)), 0)  # the job ran again
        self.assertEqual(Notification.objects.filter(kind=Notification.UPCOMING_SPLIT).count(), 1)

    def test_no_reminder_without_active_rules(self):
        self.user.payday_day = 28
        self.user.save()
        self.rule(self.savings, 1, fixed=10_000_00, status=SplitRule.PAUSED)
        self.assertEqual(services.send_upcoming_reminders(date(2026, 12, 26)), 0)

    def test_monthly_summary_once(self):
        self.rule(self.savings, 1, fixed=10_000_00)
        self.receive_salary()
        next_month = date.today().replace(day=1) + timedelta(days=32)
        self.assertEqual(services.send_monthly_summaries(next_month.replace(day=2)), 1)
        self.assertEqual(services.send_monthly_summaries(next_month.replace(day=3)), 0)
        summary = Notification.objects.get(kind=Notification.MONTHLY_SUMMARY)
        self.assertIn("₦10,000.00 went to your wallets", summary.body)

    @override_settings(JOBS_SECRET="s3cret-value")
    def test_jobs_endpoint_needs_the_secret(self):
        url = "/notifications/jobs/run/"
        self.assertEqual(self.client.post(url).status_code, 403)
        self.assertEqual(self.client.post(url, HTTP_AUTHORIZATION="Bearer wrong").status_code, 403)
        with mock.patch("notifications.services.run_scheduled_jobs", return_value={"reminders": 0}):
            response = self.client.post(url, HTTP_AUTHORIZATION="Bearer s3cret-value")
        self.assertEqual(response.json(), {"ok": True, "reminders": 0})

    @override_settings(JOBS_SECRET="")
    def test_jobs_endpoint_off_without_a_secret(self):
        self.assertEqual(self.client.post("/notifications/jobs/run/", HTTP_AUTHORIZATION="Bearer ").status_code, 403)


class PageTests(SplitTestCase):
    def test_bell_count_and_opening_marks_read(self):
        self.receive_salary()
        self.client.force_login(self.user)
        self.assertContains(self.client.get("/split-rules/"), "1 unread")
        self.assertContains(self.client.get("/notifications/"), "Salary received")
        self.assertFalse(Notification.objects.filter(read_at__isnull=True).exists())

    def test_only_own_notifications(self):
        from accounts.models import User

        other = User.objects.create_user(email="bo@example.com", password="Str0ng-pass-2026", first_name="Bo", last_name="K")
        services.notify(other, Notification.SALARY_RECEIVED, "Their secret", "x")
        self.client.force_login(self.user)
        self.assertNotContains(self.client.get("/notifications/"), "Their secret")


class SecurityAlertTests(TestCase):
    """New-login and password-changed alerts (scope §6). Mandatory: sent even with optional emails off."""

    PASSWORD = "Str0ng-pass-2026"

    def setUp(self):
        from django.utils import timezone as tz

        from accounts.models import User

        self.user = User.objects.create_user(
            email="ada@example.com", password=self.PASSWORD, first_name="Ada", last_name="Obi",
            email_verified_at=tz.now(), email_salary_received=False, email_receipts=False,
            email_reminders=False, email_monthly_summary=False,
        )

    def alerts(self):
        return Notification.objects.filter(user=self.user, kind=Notification.SECURITY_ALERT)

    def test_each_sign_in_sends_an_alert_with_the_device(self):
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(
                "/accounts/login/", {"email": "ada@example.com", "password": self.PASSWORD},
                HTTP_USER_AGENT="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36",
            )
        alert = self.alerts().get()
        self.assertEqual(alert.title, "New sign-in to your account")
        self.assertIn("Chrome on Windows", alert.body)
        self.assertEqual(len(mail.outbox), 1)  # mandatory, even though every optional email is off
        self.assertIn("If it wasn't", mail.outbox[0].body)
        self.assertEqual(alert.link, "/profile/#security")  # opens settings; nothing is reset by viewing it

    def test_a_failed_sign_in_sends_no_alert(self):
        self.client.post("/accounts/login/", {"email": "ada@example.com", "password": "wrong"})
        self.assertFalse(self.alerts().exists())

    def test_changing_the_password_in_settings_sends_an_alert(self):
        self.client.force_login(self.user)
        self.client.post("/profile/", {"section": "password", "old_password": self.PASSWORD,
                                       "new_password1": "N3w-strong-pass-2026", "new_password2": "N3w-strong-pass-2026"})
        self.assertEqual(self.alerts().get().title, "Your password was changed")

    def test_resetting_the_password_sends_an_alert(self):
        from django.contrib.auth.tokens import default_token_generator
        from django.utils.encoding import force_bytes
        from django.utils.http import urlsafe_base64_encode

        uid = urlsafe_base64_encode(force_bytes(self.user.pk))
        token = default_token_generator.make_token(self.user)
        response = self.client.get(f"/accounts/reset/{uid}/{token}/", follow=True)
        self.client.post(response.redirect_chain[-1][0], {"new_password1": "N3w-strong-pass-2026",
                                                          "new_password2": "N3w-strong-pass-2026"})
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("N3w-strong-pass-2026"))
        self.assertEqual(self.alerts().get().title, "Your password was changed")

    def test_device_names(self):
        from notifications.services import describe_device

        self.assertEqual(describe_device("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0) Safari/604.1"), "Safari on iPhone")
        self.assertEqual(describe_device("Mozilla/5.0 (Linux; Android 14) Chrome/131.0 Mobile Safari/537.36"), "Chrome on Android")
        self.assertEqual(describe_device(""), "a browser")


class WelcomeEmailTests(TestCase):
    def test_welcome_is_sent_once_when_the_email_is_verified(self):
        from accounts import services as account_services
        from accounts.models import User

        user = User.objects.create_user(email="new@example.com", password="Str0ng-pass-2026", first_name="Ngozi", last_name="Eze")
        with mock.patch.object(account_services, "verify_code", return_value=(True, "")):
            session = self.client.session
            session["pending_verification_user_id"] = user.pk
            session.save()
            with self.captureOnCommitCallbacks(execute=True):
                self.client.post("/accounts/verify-email/", {"digit": list("123456")})
        welcome = Notification.objects.get(user=user, kind=Notification.WELCOME)
        self.assertIn("verify your identity", welcome.body)
        self.assertEqual([m.subject for m in mail.outbox], ["PaySplit: Welcome to PaySplit"])
        services.welcome(user)  # a second call (e.g. verifying again) sends nothing new
        self.assertEqual(Notification.objects.filter(user=user, kind=Notification.WELCOME).count(), 1)
