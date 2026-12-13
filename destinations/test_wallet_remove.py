"""Removing a Wallet (PRD 7.4, 10): only when empty, history kept, its split rule paused and never redirected."""
from ledger.models import LedgerEntry
from splits.models import SplitRule
from splits.tests import SplitTestCase

from .models import Wallet
from .services import move_to_salary, new_move_reference


class WalletRemoveTests(SplitTestCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.user)
        self.save_rule = self.rule(self.savings, 1, fixed=10_000_00)

    def remove(self):
        return self.client.post(f"/destinations/wallets/{self.savings.pk}/remove/")

    def test_asks_first(self):
        response = self.client.get(f"/destinations/wallets/{self.savings.pk}/remove/")
        self.assertContains(response, "Remove Wallet")
        self.assertIsNone(Wallet.all_objects.get(pk=self.savings.pk).archived_at)

    def test_cannot_remove_a_wallet_with_money(self):
        self.receive_salary()
        response = self.client.get(f"/destinations/wallets/{self.savings.pk}/remove/")
        self.assertContains(response, "Move it back to your salary account first")
        self.remove()
        self.assertIsNone(Wallet.all_objects.get(pk=self.savings.pk).archived_at)

    def test_empty_wallet_is_removed_history_kept_and_rule_paused(self):
        self.receive_salary()
        move_to_salary(self.savings, 10_000_00, new_move_reference())  # empty it first
        history = LedgerEntry.objects.filter(account=self.savings.ledger_account).count()

        self.assertRedirects(self.remove(), "/destinations/")
        wallet = Wallet.all_objects.get(pk=self.savings.pk)
        self.assertIsNotNone(wallet.archived_at)
        self.assertFalse(Wallet.objects.filter(pk=wallet.pk).exists())  # hidden from lists
        self.assertEqual(LedgerEntry.objects.filter(account=wallet.ledger_account).count(), history)
        self.save_rule.refresh_from_db()
        self.assertEqual(self.save_rule.status, SplitRule.PAUSED)
        self.assertEqual(self.client.get(f"/destinations/wallets/{wallet.pk}/").status_code, 404)
        self.assertContains(self.client.get("/transactions/"), "Savings wallet")  # still in transactions

    def test_rule_of_a_removed_wallet_cannot_be_activated_again(self):
        self.remove()
        self.client.post(f"/split-rules/{self.save_rule.pk}/toggle/")
        self.save_rule.refresh_from_db()
        self.assertEqual(self.save_rule.status, SplitRule.PAUSED)

    def test_someone_elses_wallet_gives_404(self):
        from accounts.models import User

        other = User.objects.create_user(email="bo@example.com", password="Str0ng-pass-2026", first_name="Bo", last_name="K")
        self.client.force_login(other)
        self.assertEqual(self.remove().status_code, 404)
