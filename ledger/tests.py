from django.test import TestCase

from accounts.models import User

from .models import LedgerEntry, LedgerTransaction
from .money import format_naira, naira_to_kobo, percent_of
from .services import (
    LedgerError,
    balance_of,
    create_wallet_account,
    get_external_account,
    get_payouts_in_transit_account,
    get_salary_account,
    post_transaction,
    transfer,
)


class MoneyTests(TestCase):
    def test_naira_text_becomes_exact_kobo(self):
        self.assertEqual(naira_to_kobo("600000.00"), 60000000)
        self.assertEqual(naira_to_kobo("0.10"), 10)

    def test_more_than_two_decimal_places_is_rejected(self):
        with self.assertRaises(ValueError):
            naira_to_kobo("10.005")

    def test_percentages_round_down(self):
        self.assertEqual(percent_of(33333, 10), 3333)  # 3,333.3 becomes 3,333
        self.assertEqual(percent_of(60000000, 10), 6000000)

    def test_format_naira(self):
        self.assertEqual(format_naira(60000050), "₦600,000.50")
        self.assertEqual(format_naira(-500), "-₦5.00")


class LedgerTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(email="david@example.com", password="Str0ng-pass-2026")
        self.external = get_external_account()
        self.salary = get_salary_account(self.user)
        self.wallet = create_wallet_account(self.user, "Savings")
        self.in_transit = get_payouts_in_transit_account()

    def test_system_and_salary_accounts_are_created_once(self):
        self.assertEqual(get_external_account(), self.external)
        self.assertEqual(get_salary_account(self.user), self.salary)

    def test_transfer_moves_money_and_balances_follow(self):
        transfer(self.external, self.salary, 60000000, "pay-in-1", "Salary arrives")
        self.assertEqual(balance_of(self.salary), 60000000)
        self.assertEqual(balance_of(self.external), -60000000)

    def test_unbalanced_transaction_is_rejected_and_nothing_is_saved(self):
        with self.assertRaises(LedgerError):
            post_transaction("bad-1", "Unbalanced", [(self.external, -100), (self.salary, 90)])
        self.assertEqual(LedgerTransaction.objects.count(), 0)
        self.assertEqual(LedgerEntry.objects.count(), 0)

    def test_float_amounts_are_rejected(self):
        with self.assertRaises(LedgerError):
            post_transaction("bad-2", "Float", [(self.external, -10.5), (self.salary, 10.5)])

    def test_zero_and_negative_transfers_are_rejected(self):
        with self.assertRaises(LedgerError):
            transfer(self.external, self.salary, 0, "bad-3", "Zero")
        with self.assertRaises(LedgerError):
            transfer(self.external, self.salary, -500, "bad-4", "Negative")

    def test_same_reference_is_recorded_only_once(self):
        first = transfer(self.external, self.salary, 1000, "pay-in-2", "Salary arrives")
        second = transfer(self.external, self.salary, 1000, "pay-in-2", "Salary arrives again")
        self.assertEqual(first, second)
        self.assertEqual(balance_of(self.salary), 1000)

    def test_entries_cannot_be_changed_or_deleted(self):
        transfer(self.external, self.salary, 1000, "pay-in-3", "Salary arrives")
        entry = LedgerEntry.objects.first()
        entry.amount_kobo = 5
        with self.assertRaises(ValueError):
            entry.save()
        with self.assertRaises(ValueError):
            entry.delete()

    def test_full_salary_example_balances(self):
        # 600,000 arrives; 200,000 to savings; 100,000 to Mum, first pending, then confirmed
        transfer(self.external, self.salary, 60000000, "s-1", "Salary arrives")
        transfer(self.salary, self.wallet, 20000000, "s-2", "To savings wallet")
        transfer(self.salary, self.in_transit, 10000000, "s-3", "To Mum (pending)")
        transfer(self.in_transit, self.external, 10000000, "s-4", "To Mum (confirmed by the bank)")

        self.assertEqual(balance_of(self.salary), 30000000)
        self.assertEqual(balance_of(self.wallet), 20000000)
        self.assertEqual(balance_of(self.in_transit), 0)
        # Across the whole ledger, money is only moved, never created or lost
        total = sum(entry.amount_kobo for entry in LedgerEntry.objects.all())
        self.assertEqual(total, 0)

    def test_failed_transfer_returns_money_to_the_salary_account(self):
        transfer(self.external, self.salary, 10000000, "f-1", "Salary arrives")
        transfer(self.salary, self.in_transit, 10000000, "f-2", "To Mum (pending)")
        transfer(self.in_transit, self.salary, 10000000, "f-3", "To Mum failed: money returned")
        self.assertEqual(balance_of(self.salary), 10000000)
        self.assertEqual(balance_of(self.in_transit), 0)
