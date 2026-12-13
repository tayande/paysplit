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
        self.assertNotContains(failed, '<span class="chip">Salary received')
        self.assertContains(self.client.get("/transactions/?status=success"), "Payout returned")

    def test_direction_and_date_filters(self):
        self.receive_salary()
        money_in = self.client.get("/transactions/?direction=in")
        self.assertContains(money_in, "Salary received")
        self.assertNotContains(money_in, '<span class="chip">Split to wallet')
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
        self.assertEqual(lines[0], "Date,Reference,Type,Description,From,To,Status,Money in (NGN),Money out (NGN)")
        self.assertTrue(any(line.endswith(",100000.00,") for line in lines))
        self.assertTrue(any(line.endswith(",,10000.00") for line in lines))

    def test_csv_cells_cannot_start_a_formula(self):
        from .views import _safe_cell

        self.assertEqual(_safe_cell('=HYPERLINK("http://evil")'), '\'=HYPERLINK("http://evil")')
        self.assertEqual(_safe_cell("-5"), "'-5")
        self.assertEqual(_safe_cell("Split to Mum"), "Split to Mum")


class TransactionFilterAndPdfTests(SplitTestCase):
    """PRD FR-22 (type, wallet and beneficiary filters; source and destination) and FR-23 (receipts, PDFs)."""

    def setUp(self):
        super().setUp()
        self.client.force_login(self.user)
        self.rule(self.savings, 1, fixed=10_000_00)
        self.rule(self.mum, 2, fixed=5_000_00)
        self.credit = self.receive_salary()

    def chips(self, url):
        return self.client.get(url).content.decode().count('<span class="chip">')

    def test_type_filter(self):
        response = self.client.get("/transactions/?type=wallet")
        self.assertContains(response, '<span class="chip">Split to wallet')
        self.assertNotContains(response, '<span class="chip">Salary received')
        self.assertEqual(self.chips("/transactions/?type=beneficiary"), 1)
        self.assertEqual(self.chips("/transactions/?type=salary"), 1)
        self.assertEqual(self.chips("/transactions/?type=nonsense"), 3)  # unknown type: all

    def test_wallet_and_beneficiary_filter(self):
        self.assertEqual(self.chips(f"/transactions/?destination=wallet-{self.savings.pk}"), 1)
        self.assertEqual(self.chips(f"/transactions/?destination=wallet-{self.rent.pk}"), 0)
        response = self.client.get(f"/transactions/?destination=beneficiary-{self.mum.pk}")
        self.assertContains(response, '<span class="chip">Payout to beneficiary')
        self.assertNotContains(response, '<span class="chip">Split to wallet')

    def test_someone_elses_wallet_is_ignored(self):
        other = User.objects.create_user(email="bo@example.com", password="Str0ng-pass-2026", first_name="Bo", last_name="K")
        from destinations.services import create_wallet
        theirs = create_wallet(other, "Theirs", "savings", "green")
        self.assertEqual(self.chips(f"/transactions/?destination=wallet-{theirs.pk}"), 3)  # filter dropped

    def test_source_and_destination_shown(self):
        response = self.client.get("/transactions/")
        self.assertContains(response, "Savings wallet")
        self.assertContains(response, "Salary account")

    def test_receipt_shows_provider_reference_fee_and_split(self):
        salary = self.client.get(f"/transactions/{self.credit.ledger_transaction.reference}/")
        self.assertContains(salary, "Payment provider reference")
        self.assertContains(salary, self.credit.provider_credit_id)
        self.assertContains(salary, "Fee")
        item = self.client.get("/transactions/").context["rows"]
        payout = next(r for r in item if r["type_key"] == "beneficiary")
        receipt = self.client.get(f"/transactions/{payout['reference']}/")
        self.assertContains(receipt, "Split rule")
        self.assertContains(receipt, f"/split-rules/{payout['item'].rule.pk}/")
        self.assertContains(receipt, f"/split-rules/history/{payout['item'].execution.pk}/")

    def test_receipt_pdf(self):
        reference = self.credit.ledger_transaction.reference
        response = self.client.get(f"/transactions/{reference}/receipt.pdf")
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertTrue(response.content.startswith(b"%PDF"))
        other = User.objects.create_user(email="bo@example.com", password="Str0ng-pass-2026", first_name="Bo", last_name="K")
        self.client.force_login(other)
        self.assertEqual(self.client.get(f"/transactions/{reference}/receipt.pdf").status_code, 404)

    def test_statement_pdf(self):
        response = self.client.get("/transactions/statement.pdf?from=2000-01-01")
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertTrue(response.content.startswith(b"%PDF"))
        self.assertIn("attachment", response["Content-Disposition"])

    def test_statement_totals_reconcile(self):
        from datetime import timedelta

        from django.utils import timezone

        from ledger.services import balance_of, get_salary_account
        from transactions.services import statement_summary

        everything = statement_summary(self.user)
        self.assertEqual(everything["opening"], 0)
        self.assertEqual(everything["closing"], balance_of(get_salary_account(self.user)))
        self.assertEqual(everything["money_in"] - everything["money_out"], everything["closing"])
        tomorrow = timezone.localdate() + timedelta(days=1)
        later = statement_summary(self.user, start=tomorrow)
        self.assertEqual(later["opening"], everything["closing"])  # opening = balance before the period
        self.assertEqual((later["money_in"], later["money_out"]), (0, 0))

    def test_pdf_needs_sign_in(self):
        self.client.logout()
        self.assertEqual(self.client.get("/transactions/statement.pdf").status_code, 302)
