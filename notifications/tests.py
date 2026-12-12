from datetime import date, timedelta
from unittest import mock

from django.core import mail
from django.test import override_settings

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
