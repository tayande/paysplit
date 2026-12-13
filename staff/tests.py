from datetime import timedelta
from decimal import Decimal

from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from destinations.services import create_wallet
from destinations.services import wallet_balance
from kyc.models import KycVerification
from payments.models import SalaryAccount, SalaryCredit
from splits.models import SplitRule

from . import services
from audit.models import AuditLog

PASSWORD = "Str0ng-pass-2026"


def make_customer(email="ada@example.com", approved=True, with_account=True):
    user = User.objects.create_user(
        email=email, password=PASSWORD, first_name="Ada", last_name="Obi", country="NG",
        phone_number="+2348034567890", email_verified_at=timezone.now(),
        kyc_status=User.KYC_APPROVED if approved else "in_progress",
        expected_salary_kobo=250_000_00, payday_day=25,
    )
    if with_account:
        SalaryAccount.objects.create(
            user=user, provider="fake", reference=f"ref-{email}", status=SalaryAccount.ACTIVE,
            bank_name="Wema bank", account_number="4007609167", account_name="Ada Obi",
        )
    return user


class StaffTestCase(TestCase):
    def setUp(self):
        self.staff = User.objects.create_user(
            email="admin@paysplit.test", password=PASSWORD, first_name="Grace", last_name="Admin",
            is_staff=True, email_verified_at=timezone.now(),
        )
        self.customer = make_customer()

    def sign_in_staff(self):
        self.client.force_login(self.staff)


class AccessTests(StaffTestCase):
    def test_signed_out_visitors_go_to_staff_login(self):
        response = self.client.get(reverse("staff:overview"))
        self.assertRedirects(response, reverse("staff:login"))

    def test_customers_get_not_found(self):
        self.client.force_login(self.customer)
        for name in ("staff:overview", "staff:users", "staff:settings"):
            self.assertEqual(self.client.get(reverse(name)).status_code, 404)
        self.assertEqual(self.client.get(reverse("staff:user_detail", args=[self.customer.pk])).status_code, 404)

    def test_staff_cannot_open_another_staff_account_as_a_user(self):
        self.sign_in_staff()
        self.assertEqual(self.client.get(reverse("staff:user_detail", args=[self.staff.pk])).status_code, 404)


class LoginTests(StaffTestCase):
    def test_staff_can_sign_in_and_it_is_audited(self):
        response = self.client.post(reverse("staff:login"), {"email": "admin@paysplit.test", "password": PASSWORD})
        self.assertRedirects(response, reverse("staff:overview"))
        self.assertTrue(AuditLog.objects.filter(actor=self.staff, action=AuditLog.STAFF_LOGIN).exists())

    def test_a_customer_is_refused_with_the_same_message_as_a_wrong_password(self):
        response = self.client.post(reverse("staff:login"), {"email": "ada@example.com", "password": PASSWORD})
        self.assertContains(response, "Incorrect email or password.")
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertTrue(AuditLog.objects.filter(action=AuditLog.STAFF_LOGIN_REFUSED, details="ada@example.com").exists())

    def test_wrong_password_is_refused(self):
        response = self.client.post(reverse("staff:login"), {"email": "admin@paysplit.test", "password": "wrong"})
        self.assertContains(response, "Incorrect email or password.")

    def test_sign_out_returns_to_staff_login(self):
        self.sign_in_staff()
        response = self.client.post(reverse("staff:logout"))
        self.assertRedirects(response, reverse("staff:login"))


class OverviewTests(StaffTestCase):
    def test_numbers_count_customers_only(self):
        make_customer("bola@example.com", approved=False, with_account=False)
        numbers = services.overview_numbers()
        self.assertEqual(numbers["total"], 2)  # the staff account is not counted
        self.assertEqual(numbers["verified"], 1)
        self.assertEqual(numbers["pending"], 1)
        self.assertEqual(numbers["unverified"], 1)
        self.assertEqual(numbers["rate"], 50)

    def test_overview_page_shows_recent_users(self):
        self.sign_in_staff()
        response = self.client.get(reverse("staff:overview"))
        self.assertContains(response, "Hello, Grace")
        self.assertContains(response, "ada@example.com")


@override_settings(PAYMENTS_SANDBOX=True)
class PaySalaryTests(StaffTestCase):
    def test_pay_salary_records_and_splits_it(self):
        savings = create_wallet(self.customer, "Savings", "savings", "green")
        SplitRule.objects.create(user=self.customer, name="Save", wallet=savings, amount_type=SplitRule.PERCENTAGE,
                                 percent=Decimal("10"), priority=1, status=SplitRule.ACTIVE)
        self.sign_in_staff()

        response = self.client.post(reverse("staff:pay_salary", args=[self.customer.pk]), {"amount": "250,000"})

        credit = SalaryCredit.objects.get(salary_account__user=self.customer)
        self.assertRedirects(response, reverse("staff:salary_detail", args=[credit.pk]))  # straight to the breakdown
        self.assertTrue(credit.is_simulated)
        self.assertEqual(credit.paid_by, self.staff)
        self.assertEqual(credit.amount_kobo, 250_000_00)
        self.assertEqual(wallet_balance(savings), 25_000_00)  # 10% split straight away
        self.assertTrue(AuditLog.objects.filter(actor=self.staff, action=AuditLog.PAY_SALARY,
                                                target_user=self.customer).exists())

    def test_users_list_shows_paid_after_payment(self):
        self.sign_in_staff()
        self.client.post(reverse("staff:pay_salary", args=[self.customer.pk]), {"amount": "1000"})
        response = self.client.get(reverse("staff:users"))
        self.assertContains(response, "paid-label")
        self.assertTrue(services.paid_this_month(self.customer))

    def test_pop_up_starts_at_expected_salary(self):
        self.sign_in_staff()
        response = self.client.get(reverse("staff:pay_salary", args=[self.customer.pk]))
        self.assertContains(response, 'value="250,000"')

    def test_refused_without_a_salary_account(self):
        bola = make_customer("bola@example.com", with_account=False)
        self.sign_in_staff()
        self.client.post(reverse("staff:pay_salary", args=[bola.pk]), {"amount": "1000"})
        self.assertFalse(SalaryCredit.objects.exists())
        self.assertTrue(AuditLog.objects.filter(action=AuditLog.PAY_SALARY_REFUSED, target_user=bola).exists())

    @override_settings(PAYMENTS_SANDBOX=False)
    def test_refused_with_live_keys(self):
        self.sign_in_staff()
        self.client.post(reverse("staff:pay_salary", args=[self.customer.pk]), {"amount": "1000"})
        self.assertFalse(SalaryCredit.objects.exists())
        self.assertTrue(AuditLog.objects.filter(action=AuditLog.PAY_SALARY_REFUSED).exists())

    def test_amount_must_be_valid(self):
        self.sign_in_staff()
        response = self.client.post(reverse("staff:pay_salary", args=[self.customer.pk]), {"amount": "abc"})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(SalaryCredit.objects.exists())


class UserFilterTests(StaffTestCase):
    def test_search_and_verified_filter(self):
        make_customer("bola@example.com", approved=False, with_account=False)
        self.sign_in_staff()
        response = self.client.get(reverse("staff:users"), {"kyc": "unverified"})
        self.assertContains(response, "bola@example.com")
        self.assertNotContains(response, "ada@example.com")
        response = self.client.get(reverse("staff:users"), {"q": "ada@"})
        self.assertContains(response, "ada@example.com")
        self.assertNotContains(response, "bola@example.com")


class UserDetailTests(StaffTestCase):
    def test_every_tab_opens_and_viewing_is_audited(self):
        KycVerification.objects.create(user=self.customer, provider="fake", id_type="bvn",
                                       id_number_masked="*******2222", status="approved",
                                       liveness_score=90, match_confidence=95)
        create_wallet(self.customer, "Savings", "savings", "green")
        self.sign_in_staff()
        for tab in ("transactions", "split", "wallets", "beneficiary", "profile"):
            response = self.client.get(reverse("staff:user_detail", args=[self.customer.pk]), {"tab": tab})
            self.assertEqual(response.status_code, 200, tab)
        self.assertContains(response, "*******2222")
        self.assertNotContains(response, "+2348034567890")  # phone shown masked
        self.assertEqual(AuditLog.objects.filter(action=AuditLog.VIEW_USER, target_user=self.customer).count(), 5)


class SettingsTests(StaffTestCase):
    def test_update_name_and_phone(self):
        self.sign_in_staff()
        response = self.client.post(reverse("staff:settings"), {
            "form": "profile", "first_name": "Gracie", "last_name": "Admin", "country": "NG",
            "phone_number": "803 456 7890",
        })
        self.assertRedirects(response, reverse("staff:settings"))
        self.staff.refresh_from_db()
        self.assertEqual(self.staff.first_name, "Gracie")
        self.assertEqual(self.staff.phone_number, "+2348034567890")
        self.assertTrue(AuditLog.objects.filter(action=AuditLog.UPDATE_PROFILE).exists())

    def test_change_password_keeps_you_signed_in(self):
        self.sign_in_staff()
        response = self.client.post(reverse("staff:settings"), {
            "form": "password", "old_password": PASSWORD,
            "new_password1": "N3w-strong-pass-2026", "new_password2": "N3w-strong-pass-2026",
        })
        self.assertRedirects(response, reverse("staff:settings"))
        self.staff.refresh_from_db()
        self.assertTrue(self.staff.check_password("N3w-strong-pass-2026"))
        self.assertEqual(self.client.get(reverse("staff:settings")).status_code, 200)
        self.assertTrue(AuditLog.objects.filter(action=AuditLog.CHANGE_PASSWORD).exists())

    def test_wrong_current_password_is_refused(self):
        self.sign_in_staff()
        self.client.post(reverse("staff:settings"), {
            "form": "password", "old_password": "nope",
            "new_password1": "N3w-strong-pass-2026", "new_password2": "N3w-strong-pass-2026",
        })
        self.staff.refresh_from_db()
        self.assertTrue(self.staff.check_password(PASSWORD))


@override_settings(PAYMENTS_SANDBOX=True)
class SalaryRunTests(StaffTestCase):
    def setUp(self):
        super().setUp()
        self.savings = create_wallet(self.customer, "Savings", "savings", "green")
        SplitRule.objects.create(user=self.customer, name="Save", wallet=self.savings, amount_type=SplitRule.FIXED,
                                 fixed_kobo=20_000_00, priority=1, status=SplitRule.ACTIVE)
        SplitRule.objects.create(user=self.customer, name="Big", wallet=create_wallet(self.customer, "Car", "other", "blue"),
                                 amount_type=SplitRule.FIXED, fixed_kobo=900_000_00, priority=2, status=SplitRule.ACTIVE)
        self.sign_in_staff()
        self.client.post(reverse("staff:pay_salary", args=[self.customer.pk]), {"amount": "100,000"})
        self.credit = SalaryCredit.objects.get()

    def test_breakdown_shows_requested_allocated_skipped_and_remaining(self):
        breakdown = services.salary_breakdown(self.credit)
        self.assertEqual([r["requested"] for r in breakdown["rows"]], [20_000_00, 900_000_00])
        self.assertEqual([r["allocated"] for r in breakdown["rows"]], [20_000_00, 0])  # the second was skipped
        self.assertEqual(breakdown["remaining"], 80_000_00)
        response = self.client.get(reverse("staff:salary_detail", args=[self.credit.pk]))
        self.assertContains(response, "Skipped")
        self.assertContains(response, "Grace Admin")  # which administrator paid it

    def test_runs_list_and_filters(self):
        response = self.client.get(reverse("staff:salaries"))
        self.assertContains(response, self.credit.ledger_transaction.reference)
        response = self.client.get(reverse("staff:salaries"), {"status": "failed"})
        self.assertNotContains(response, self.credit.ledger_transaction.reference)
        response = self.client.get(reverse("staff:salaries"), {"source": "employer"})
        self.assertNotContains(response, self.credit.ledger_transaction.reference)
        response = self.client.get(reverse("staff:salaries"), {"source": "admin", "from": "2000-01-01", "to": "2000-01-02"})
        self.assertNotContains(response, self.credit.ledger_transaction.reference)

    def test_admin_source_lists_only_admin_runs(self):
        from payments.services import simulate_salary_credit
        simulate_salary_credit(self.customer.salary_account, 1000_00)  # e.g. the simulate_salary command
        self.assertEqual(services.salary_transactions(source="admin").count(), 1)
        self.assertEqual(services.salary_transactions().count(), 2)  # all salaries on the platform

    def test_detail_shows_provider_reference_and_amounts(self):
        response = self.client.get(reverse("staff:salary_detail", args=[self.credit.pk]))
        self.assertContains(response, self.credit.provider_credit_id)
        self.assertContains(response, "Amount submitted")
        self.assertContains(response, "Amount confirmed")

    def test_user_split_tab_shows_rules_and_history(self):
        response = self.client.get(reverse("staff:user_detail", args=[self.customer.pk]), {"tab": "split"})
        self.assertContains(response, "Split History")
        self.assertContains(response, reverse("staff:salary_detail", args=[self.credit.pk]))


class AuditLogPageTests(StaffTestCase):
    def test_lists_entries_with_search_and_action_filter(self):
        AuditLog.objects.create(actor=self.customer, action=AuditLog.LOGIN)
        AuditLog.objects.create(action=AuditLog.PAYOUT_PAID, target_user=self.customer, details="to Mum")
        self.sign_in_staff()
        response = self.client.get(reverse("staff:audit_log"), {"action": AuditLog.PAYOUT_PAID})
        self.assertContains(response, "to Mum")
        self.assertContains(response, "System")
        self.assertNotContains(response, "<td>Signed in</td>", html=False)
        response = self.client.get(reverse("staff:audit_log"), {"q": "nothing-like-this"})
        self.assertContains(response, "Nothing matches.")

    def test_customers_cannot_open_it(self):
        self.client.force_login(self.customer)
        self.assertEqual(self.client.get(reverse("staff:audit_log")).status_code, 404)


class SeparationTests(StaffTestCase):
    def test_staff_are_sent_to_the_staff_area_from_customer_pages(self):
        self.sign_in_staff()
        for path in ("/dashboard/", "/split-rules/", "/"):
            self.assertRedirects(self.client.get(path), reverse("staff:overview"), fetch_redirect_response=False)
        self.assertEqual(self.client.get(reverse("staff:users")).status_code, 200)

    def test_customer_login_refuses_staff_accounts(self):
        response = self.client.post(reverse("accounts:login"), {"email": "admin@paysplit.test", "password": PASSWORD})
        self.assertContains(response, "This is a staff account")
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_staff_reset_emails_only_staff_and_customer_reset_only_customers(self):
        from django.core import mail
        self.client.post(reverse("staff:password_reset"), {"email": "ada@example.com"})
        self.client.post(reverse("accounts:password_reset"), {"email": "admin@paysplit.test"})
        self.assertEqual(len(mail.outbox), 0)
        self.client.post(reverse("staff:password_reset"), {"email": "admin@paysplit.test"})
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("/staff/reset/", mail.outbox[0].body)  # the link leads back to the staff pages


@override_settings(PAYMENTS_SANDBOX=True)
class EligibilityTests(StaffTestCase):
    def test_ineligible_users_show_the_reason_and_cannot_be_paid(self):
        bola = make_customer("bola@example.com", approved=False, with_account=False)
        self.sign_in_staff()
        response = self.client.get(reverse("staff:users"))
        self.assertContains(response, "Not verified")
        response = self.client.get(reverse("staff:pay_salary", args=[bola.pk]))
        self.assertContains(response, "cannot be paid yet")
        self.client.post(reverse("staff:pay_salary", args=[bola.pk]), {"amount": "1000"})
        self.assertFalse(SalaryCredit.objects.exists())

    def test_a_user_paid_this_month_can_still_be_paid(self):
        self.sign_in_staff()
        self.client.post(reverse("staff:pay_salary", args=[self.customer.pk]), {"amount": "1000"})
        response = self.client.get(reverse("staff:users"))
        self.assertContains(response, reverse("staff:pay_salary", args=[self.customer.pk]))
        self.client.post(reverse("staff:pay_salary", args=[self.customer.pk]), {"amount": "2000"})
        self.assertEqual(SalaryCredit.objects.count(), 2)

    def test_pop_up_lists_active_rules_before_paying(self):
        savings = create_wallet(self.customer, "Savings", "savings", "green")
        SplitRule.objects.create(user=self.customer, name="Save", wallet=savings, amount_type=SplitRule.PERCENTAGE,
                                 percent=Decimal("10"), priority=1, status=SplitRule.ACTIVE)
        self.sign_in_staff()
        response = self.client.get(reverse("staff:pay_salary", args=[self.customer.pk]))
        self.assertContains(response, "Active split rules")
        self.assertContains(response, "Savings")
        self.assertContains(response, "10%")

    def test_overview_shows_sandbox_total_separately(self):
        self.sign_in_staff()
        self.client.post(reverse("staff:pay_salary", args=[self.customer.pk]), {"amount": "1000"})
        self.assertEqual(services.overview_numbers()["sandbox_paid"], 1000_00)
        self.assertContains(self.client.get(reverse("staff:overview")), "sandbox tests")


class SuccessMetricsTests(StaffTestCase):
    """PRD 4.2: the launch success metrics on the staff overview."""

    def test_metrics_figures(self):
        create_wallet(self.customer, "Savings", "savings", "green")
        make_customer(email="second@example.com")
        metrics = {name: value for name, value, _ in services.success_metrics()}
        self.assertEqual(metrics["Wallet creation"], "50% (1 of 2)")
        self.assertEqual(metrics["Duplicate executions"], "0")
        self.assertEqual(metrics["Transfer failure rate"], "-")  # nothing to measure yet

    def test_overview_shows_metrics(self):
        self.sign_in_staff()
        response = self.client.get(reverse("staff:overview"))
        self.assertContains(response, "Success Metrics")
        self.assertContains(response, "KYC completion")
