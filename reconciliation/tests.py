"""Reconciliation alerts: mismatches are detected and surfaced (scope §5)."""
from datetime import timedelta
from unittest import mock

from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from audit.models import AuditLog
from ledger.models import LedgerAccount, LedgerEntry, LedgerTransaction
from notifications.services import run_scheduled_jobs
from payments.provider import TransferResult
from splits.models import SplitItem
from splits.services import apply_transfer_result
from splits.tests import SplitTestCase

from . import services
from .models import ReconciliationAlert


class StuckPayoutTests(SplitTestCase):
    def setUp(self):
        super().setUp()
        self.provider.answer = TransferResult.PENDING  # the bank never answers
        self.rule(self.mum, 1, fixed=25_000_00)
        self.receive_salary()
        self.item = SplitItem.objects.get()

    def test_no_alert_before_24_hours(self):
        self.assertEqual(services.check_stuck_payouts(), 0)
        self.assertFalse(ReconciliationAlert.objects.exists())

    def test_alert_after_24_hours_raised_once(self):
        later = timezone.now() + timedelta(hours=25)
        services.check_stuck_payouts(later)
        services.check_stuck_payouts(later)  # the next hourly run must not duplicate it
        alert = ReconciliationAlert.objects.get()
        self.assertEqual(alert.kind, ReconciliationAlert.STUCK_PAYOUT)
        self.assertEqual(alert.reference, self.item.reference)
        self.assertEqual(alert.user, self.user)
        self.assertEqual(alert.amount_kobo, 25_000_00)

    def test_alert_closes_itself_when_the_bank_answers(self):
        services.check_stuck_payouts(timezone.now() + timedelta(hours=25))
        apply_transfer_result(self.item, TransferResult(TransferResult.SUCCEEDED))
        services.check_stuck_payouts(timezone.now() + timedelta(hours=26))
        alert = ReconciliationAlert.objects.get()
        self.assertFalse(alert.is_open)
        self.assertIn("successful", alert.resolution_note)


class ProviderMismatchTests(SplitTestCase):
    def test_provider_contradicting_a_final_result_raises_an_alert(self):
        self.provider.answer = TransferResult.FAILED
        self.rule(self.mum, 1, fixed=25_000_00)
        self.receive_salary()
        item = SplitItem.objects.get()
        self.assertEqual(item.status, SplitItem.FAILED)  # money already returned to the salary account
        apply_transfer_result(item, TransferResult(TransferResult.SUCCEEDED))  # HePaid now says it was paid
        alert = ReconciliationAlert.objects.get(kind=ReconciliationAlert.PROVIDER_MISMATCH)
        self.assertIn("HePaid now says succeeded", alert.details)
        item.refresh_from_db()
        self.assertEqual(item.status, SplitItem.FAILED)  # nothing is changed automatically; a person decides

    def test_repeating_the_same_answer_is_not_a_mismatch(self):
        self.rule(self.mum, 1, fixed=25_000_00)
        self.receive_salary()
        item = SplitItem.objects.get()
        apply_transfer_result(item, TransferResult(TransferResult.SUCCEEDED))  # already successful
        self.assertFalse(ReconciliationAlert.objects.exists())


class LedgerBalanceTests(SplitTestCase):
    def test_a_balanced_ledger_raises_nothing(self):
        self.rule(self.savings, 1, fixed=10_000_00)
        self.receive_salary()
        self.assertEqual(services.check_ledger_balanced(), 0)

    def test_an_unbalanced_transaction_raises_an_alert(self):
        account = LedgerAccount.objects.first()
        broken = LedgerTransaction.objects.create(reference="BROKEN-1", description="Recorded wrongly")
        LedgerEntry.objects.create(transaction=broken, account=account, amount_kobo=500)
        self.assertEqual(services.check_ledger_balanced(), 1)
        alert = ReconciliationAlert.objects.get(kind=ReconciliationAlert.LEDGER_UNBALANCED)
        self.assertEqual(alert.reference, "BROKEN-1")


class HourlyJobTests(SplitTestCase):
    def test_the_hourly_jobs_run_the_checks(self):
        with mock.patch("payments.get_provider", return_value=self.provider), \
                mock.patch("payments.services.sync_salary_credits", return_value=0):
            result = run_scheduled_jobs()
        self.assertEqual(result["reconciliation"], {"stuck_payouts": 0, "unbalanced_transactions": 0})


class StaffAlertPageTests(SplitTestCase):
    def setUp(self):
        super().setUp()
        self.staff = User.objects.create_user(email="admin@paysplit.test", password="Str0ng-pass-2026",
                                              first_name="Grace", last_name="Admin", is_staff=True)
        self.alert = services.raise_alert(ReconciliationAlert.STUCK_PAYOUT, "SPL-9-9", "Waiting for the bank",
                                          user=self.user, amount_kobo=25_000_00)
        self.client.force_login(self.staff)

    def test_overview_shows_the_count_and_the_page_lists_alerts(self):
        self.assertContains(self.client.get(reverse("staff:overview")), "1 reconciliation alert needs attention")
        response = self.client.get(reverse("staff:alerts"))
        self.assertContains(response, "SPL-9-9")
        self.assertContains(response, "₦25,000")

    def test_closing_needs_a_note_and_is_audited(self):
        self.client.post(reverse("staff:alerts"), {"alert": self.alert.pk, "note": ""})
        self.alert.refresh_from_db()
        self.assertTrue(self.alert.is_open)
        self.client.post(reverse("staff:alerts"), {"alert": self.alert.pk, "note": "Bank confirmed by phone"})
        self.alert.refresh_from_db()
        self.assertFalse(self.alert.is_open)
        self.assertEqual(self.alert.resolved_by, self.staff)
        self.assertTrue(AuditLog.objects.filter(action=AuditLog.ALERT_RESOLVED).exists())

    def test_customers_cannot_see_alerts(self):
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(reverse("staff:alerts")).status_code, 404)


class StaffBellTests(StaffAlertPageTests):
    def test_bell_shows_the_open_count_on_every_staff_page(self):
        for name in ("staff:users", "staff:settings", "staff:audit_log"):
            response = self.client.get(reverse(name))
            self.assertEqual(response.context["staff_alert_count"], 1)
            self.assertContains(response, "Needs attention, 1 open alert")

    def test_bell_has_no_count_when_nothing_is_open(self):
        services.close_alert(self.alert, "Checked")
        response = self.client.get(reverse("staff:users"))
        self.assertEqual(response.context["staff_alert_count"], 0)
        self.assertNotContains(response, "tool-btn__badge")

    def test_customers_never_get_the_count(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse("transactions:list"))
        self.assertNotIn("staff_alert_count", response.context)
