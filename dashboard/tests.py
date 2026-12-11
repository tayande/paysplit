from unittest import mock

from django.utils import timezone

from destinations.models import Wallet
from splits.models import SplitRule
from splits.tests import SplitTestCase

from .forms import _ordinal


class DashboardTests(SplitTestCase):
    def setUp(self):
        super().setUp()
        self.user.setup_completed_at = timezone.now()
        self.user.save()
        self.client.force_login(self.user)

    def test_empty_dashboard(self):
        response = self.client.get("/dashboard/")
        self.assertContains(response, "Total Revenue")
        self.assertContains(response, "No activity yet")

    def test_numbers_after_a_salary_is_split(self):
        self.rule(self.savings, 1, percent="20")
        self.rule(self.mum, 2, fixed=30_000_00)
        self.receive_salary()
        response = self.client.get("/dashboard/")
        self.assertContains(response, "₦100,000")             # total revenue and baseline
        self.assertContains(response, "₦50,000")              # allocated: 20,000 + 30,000
        self.assertContains(response, "50% of Salary")
        self.assertContains(response, "50% Left for Living")
        self.assertContains(response, "Payout to beneficiary")

    def test_activity_tabs(self):
        self.rule(self.savings, 1, fixed=10_000_00)
        self.rule(self.mum, 2, fixed=5_000_00)
        self.receive_salary()
        vaults = self.client.get("/dashboard/?activity=vaults")
        self.assertContains(vaults, "Split to wallet")
        self.assertNotContains(vaults, "Payout to beneficiary")
        transfer = self.client.get("/dashboard/?activity=transfer")
        self.assertContains(transfer, "Payout to beneficiary")
        self.assertNotContains(transfer, "Split to wallet")


class SetupTests(SplitTestCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.user)

    def test_dashboard_opens_setup_until_done(self):
        self.assertRedirects(self.client.get("/dashboard/"), "/dashboard/setup/income/")

    def test_income_step_saves_and_moves_on(self):
        response = self.client.post("/dashboard/setup/income/", {"employer": "Talent  Nation", "salary": "850,000", "payday_day": "28"})
        self.assertRedirects(response, "/dashboard/setup/wallets/")
        self.user.refresh_from_db()
        self.assertEqual((self.user.employer, self.user.expected_salary_kobo, self.user.payday_day), ("Talent Nation", 850_000_00, 28))

    def test_wallet_step_can_be_left_blank_if_wallets_exist(self):
        response = self.client.post("/dashboard/setup/wallets/", {"name": "", "action": "save"})
        self.assertRedirects(response, "/dashboard/setup/recipients/")
        self.assertEqual(Wallet.objects.filter(user=self.user).count(), 2)

    def test_rule_step_finishes_setup(self):
        response = self.client.post("/dashboard/setup/rules/", {
            "name": "Rent", "priority": "1", "destination_type": "wallet", "wallet": self.rent.pk,
            "amount_type": "fixed", "value": "30,000", "action": "save"})
        self.assertRedirects(response, "/dashboard/")
        self.assertEqual(SplitRule.objects.get().status, SplitRule.ACTIVE)
        self.user.refresh_from_db()
        self.assertIsNotNone(self.user.setup_completed_at)

    def test_skip_and_close(self):
        self.assertRedirects(self.client.post("/dashboard/setup/income/", {"action": "skip"}), "/dashboard/setup/wallets/")
        self.client.post("/dashboard/setup/close/")
        self.assertEqual(self.client.get("/dashboard/").status_code, 200)

    def test_every_step_renders(self):
        with mock.patch("dashboard.views.get_provider") as provider:
            provider.return_value.list_banks.return_value = []
            for step in ["income", "wallets", "recipients", "rules"]:
                self.assertEqual(self.client.get(f"/dashboard/setup/{step}/").status_code, 200, step)
        self.assertEqual(self.client.get("/dashboard/setup/nope/").status_code, 404)

    def test_setup_needs_kyc(self):
        self.user.kyc_status = "not_started"
        self.user.save()
        self.assertRedirects(self.client.get("/dashboard/setup/income/"), "/kyc/identity/", fetch_redirect_response=False)
        self.assertEqual(self.client.get("/dashboard/").status_code, 200)  # no setup before KYC

    def test_ordinals(self):
        self.assertEqual([_ordinal(d) for d in (1, 2, 3, 4, 11, 12, 13, 21, 22, 31)],
                         ["1st", "2nd", "3rd", "4th", "11th", "12th", "13th", "21st", "22nd", "31st"])
