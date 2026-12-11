from accounts.models import User
from payments.provider import TransferResult
from splits.tests import SplitTestCase


class TransactionTests(SplitTestCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.user)
        self.rule(self.savings, 1, fixed=10_000_00)
        self.rule(self.mum, 2, fixed=5_000_00)

    def test_list_shows_salary_wallet_split_and_payout(self):
        self.receive_salary()
        response = self.client.get("/transactions/")
        for text in ["Salary received", "Split to wallet", "Payout to beneficiary", "+₦100,000", "-₦10,000"]:
            self.assertContains(response, text)

    def test_status_filter_and_failed_payout_returned(self):
        self.provider.answer = TransferResult.FAILED
        self.receive_salary()
        failed = self.client.get("/transactions/?status=failed")
        self.assertContains(failed, "Payout to beneficiary")
        self.assertNotContains(failed, "Salary received")
        self.assertContains(self.client.get("/transactions/?status=success"), "Payout returned")

    def test_direction_and_date_filters(self):
        self.receive_salary()
        money_in = self.client.get("/transactions/?direction=in")
        self.assertContains(money_in, "Salary received")
        self.assertNotContains(money_in, "Split to wallet")
        self.assertContains(self.client.get("/transactions/?from=2000-01-01&to=2000-01-02"), "No transactions match")

    def test_receipt_and_only_own(self):
        credit = self.receive_salary()
        reference = credit.ledger_transaction.reference
        self.assertContains(self.client.get(f"/transactions/{reference}/"), "Transaction receipt")
        other = User.objects.create_user(email="bo@example.com", password="Str0ng-pass-2026", first_name="Bo", last_name="K")
        self.client.force_login(other)
        self.assertEqual(self.client.get(f"/transactions/{reference}/").status_code, 404)

    def test_csv_statement(self):
        self.receive_salary()
        response = self.client.get("/transactions/statement.csv")
        self.assertEqual(response["Content-Type"], "text/csv")
        lines = response.content.decode().strip().splitlines()
        self.assertEqual(lines[0], "Date,Reference,Type,Description,Status,Money in (NGN),Money out (NGN)")
        self.assertTrue(any(line.endswith(",100000.00,") for line in lines))
        self.assertTrue(any(line.endswith(",,10000.00") for line in lines))

    def test_csv_cells_cannot_start_a_formula(self):
        from .views import _safe_cell

        self.assertEqual(_safe_cell('=HYPERLINK("http://evil")'), '\'=HYPERLINK("http://evil")')
        self.assertEqual(_safe_cell("-5"), "'-5")
        self.assertEqual(_safe_cell("Split to Mum"), "Split to Mum")
