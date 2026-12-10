from django.test import TestCase
from django.urls import reverse

from accounts.models import User
from ledger.models import LedgerAccount
from ledger.services import balance_of, get_salary_account, transfer

from .forms import parse_naira
from .models import Beneficiary, Wallet
from .services import (
    MoveError,
    archive_beneficiary,
    create_wallet,
    move_to_salary,
    target_percent,
    wallet_balance,
    wallet_totals,
)


def make_user(email="david@example.com", kyc_status=User.KYC_APPROVED):
    return User.objects.create_user(
        email=email, password="Str0ng-pass-2026", first_name="David", last_name="A", kyc_status=kyc_status
    )


class WalletServiceTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.wallet = create_wallet(self.user, "Emergency Buffer", "emergency", "orange", 150000000)
        self.salary = get_salary_account(self.user)
        # Put 200,000 naira into the wallet the way a split will: salary account to wallet
        transfer(self.salary, self.wallet.ledger_account, 20000000, "split-1", "Split to wallet")

    def test_wallet_gets_its_own_ledger_account(self):
        self.assertEqual(self.wallet.ledger_account.kind, LedgerAccount.WALLET)
        self.assertEqual(self.wallet.ledger_account.user, self.user)

    def test_balance_and_percent_come_from_the_ledger(self):
        self.assertEqual(wallet_balance(self.wallet), 20000000)
        self.assertEqual(target_percent(self.wallet, 20000000), 13)  # 200,000 of 1,500,000, rounded down

    def test_no_target_means_no_percent(self):
        wallet = create_wallet(self.user, "Anything", "other", "green", None)
        self.assertIsNone(target_percent(wallet, 0))

    def test_move_back_to_salary_account(self):
        move_to_salary(self.wallet, 5000000, "move-1")
        self.assertEqual(wallet_balance(self.wallet), 15000000)
        self.assertEqual(wallet_totals(self.wallet), {"balance": 15000000, "allocated": 20000000, "moved_back": 5000000})

    def test_same_move_reference_moves_money_once(self):
        move_to_salary(self.wallet, 5000000, "move-1")
        move_to_salary(self.wallet, 5000000, "move-1")  # double-click or refresh
        self.assertEqual(wallet_balance(self.wallet), 15000000)

    def test_cannot_move_more_than_the_balance(self):
        with self.assertRaises(MoveError):
            move_to_salary(self.wallet, 20000001, "move-2")
        self.assertEqual(wallet_balance(self.wallet), 20000000)

    def test_cannot_move_zero_or_float(self):
        for amount in (0, -100, 10.5):
            with self.assertRaises(MoveError):
                move_to_salary(self.wallet, amount, f"move-{amount}")


class ParseNairaTests(TestCase):
    def test_typed_amounts_become_kobo(self):
        self.assertEqual(parse_naira("₦1,500,000"), 150000000)
        self.assertEqual(parse_naira("2500.50"), 250050)
        self.assertIsNone(parse_naira("  "))

    def test_bad_amounts_are_rejected(self):
        from django import forms

        for text in ("abc", "0", "-5", "1.005"):
            with self.assertRaises(forms.ValidationError):
                parse_naira(text)


class BeneficiaryTests(TestCase):
    def test_masking_and_archiving(self):
        user = make_user()
        beneficiary = Beneficiary.objects.create(
            user=user, name="Funke Adebayo", bank_code="000015", bank_name="Zenith Bank",
            account_number="1029384857", account_name="FUNKE ADEBAYO", category="family",
        )
        self.assertEqual(beneficiary.masked_account_number, "*****4857")
        archive_beneficiary(beneficiary)
        beneficiary.refresh_from_db()
        self.assertIsNotNone(beneficiary.archived_at)
        self.assertTrue(Beneficiary.objects.filter(pk=beneficiary.pk).exists())  # kept, only hidden


class DestinationPageTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.client.force_login(self.user)

    def test_page_needs_login(self):
        self.client.logout()
        response = self.client.get(reverse("destinations:list"))
        self.assertEqual(response.status_code, 302)

    def test_page_shows_only_my_wallets(self):
        create_wallet(self.user, "Dec Trip Fund", "travel", "green", 150000000)
        create_wallet(make_user("other@example.com"), "Not Mine", "other", "green", None)
        response = self.client.get(reverse("destinations:list"))
        self.assertContains(response, "Dec Trip Fund")
        self.assertNotContains(response, "Not Mine")

    def test_create_wallet_with_target(self):
        response = self.client.post(
            reverse("destinations:wallet_create"),
            {"name": "  School   fees ", "category": "education", "target": "₦1,500,000", "accent_color": "purple", "action": "save"},
        )
        self.assertRedirects(response, reverse("destinations:list"))
        wallet = Wallet.objects.get(user=self.user)
        self.assertEqual((wallet.name, wallet.category, wallet.accent_color, wallet.target_kobo), ("School fees", "education", "purple", 150000000))

    def test_create_wallet_without_target(self):
        self.client.post(
            reverse("destinations:wallet_create"),
            {"name": "Rainy day", "category": "savings", "no_target": "on", "accent_color": "green", "action": "create_rule"},
        )
        self.assertIsNone(Wallet.objects.get(user=self.user).target_kobo)

    def test_target_required_unless_no_target_ticked(self):
        response = self.client.post(
            reverse("destinations:wallet_create"),
            {"name": "Rainy day", "category": "savings", "target": "", "accent_color": "green"},
        )
        self.assertContains(response, "tick No Targeted Amount")
        self.assertFalse(Wallet.objects.exists())

    def test_duplicate_wallet_name_is_rejected(self):
        create_wallet(self.user, "Rainy day", "savings", "green", None)
        response = self.client.post(
            reverse("destinations:wallet_create"),
            {"name": "RAINY DAY", "category": "savings", "no_target": "on", "accent_color": "green"},
        )
        self.assertContains(response, "already have a wallet with this name")
        self.assertEqual(Wallet.objects.count(), 1)

    def test_someone_elses_wallet_is_not_found(self):
        other = create_wallet(make_user("other@example.com"), "Not Mine", "other", "green", None)
        response = self.client.get(reverse("destinations:wallet_detail", args=[other.pk]))
        self.assertEqual(response.status_code, 404)

    def test_activity_filter_money_out(self):
        wallet = create_wallet(self.user, "Trip", "travel", "green", None)
        transfer(get_salary_account(self.user), wallet.ledger_account, 10000, "split-in-1", "Split")
        move_to_salary(wallet, 4000, "move-out-1")
        response = self.client.get(reverse("destinations:list"), {"activity": "out"})
        self.assertContains(response, "move-out-1")
        self.assertNotContains(response, "split-in-1")
        self.assertEqual(balance_of(wallet.ledger_account), 6000)


class WalletDetailTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.client.force_login(self.user)
        self.wallet = create_wallet(self.user, "Dec Trip Fund", "travel", "green", 250000000)
        transfer(get_salary_account(self.user), self.wallet.ledger_account, 26100000, "split-a", "Split")

    def test_detail_shows_balance_and_target(self):
        response = self.client.get(reverse("destinations:wallet_detail", args=[self.wallet.pk]))
        self.assertContains(response, "₦261,000")
        self.assertContains(response, "Target: ₦2,500,000")
        self.assertContains(response, "10%")

    def test_edit_wallet_and_remove_target(self):
        response = self.client.post(
            reverse("destinations:wallet_edit", args=[self.wallet.pk]),
            {"name": "December Trip", "category": "travel", "no_target": "on", "accent_color": "purple", "description": "Calabar"},
        )
        self.assertRedirects(response, reverse("destinations:wallet_detail", args=[self.wallet.pk]))
        self.wallet.refresh_from_db()
        self.assertEqual((self.wallet.name, self.wallet.target_kobo, self.wallet.accent_color), ("December Trip", None, "purple"))
        self.assertEqual(self.wallet.ledger_account.name, "Wallet: December Trip")

    def test_edit_form_starts_with_current_values(self):
        response = self.client.get(reverse("destinations:wallet_edit", args=[self.wallet.pk]))
        self.assertContains(response, 'value="2,500,000"')
        self.assertContains(response, 'value="Dec Trip Fund"')

    def test_move_review_then_confirm_once(self):
        url = reverse("destinations:wallet_move", args=[self.wallet.pk])
        review = self.client.post(url, {"amount": "1,000", "action": "review"})
        self.assertContains(review, "Confirm Move")
        reference = review.context["move_form"]["reference"].value()
        confirm = {"amount": "1,000", "reference": reference, "action": "confirm"}
        self.client.post(url, confirm)
        self.client.post(url, confirm)  # double-click
        self.assertEqual(wallet_balance(self.wallet), 26000000)
        self.assertEqual(balance_of(get_salary_account(self.user)), -26000000)

    def test_move_more_than_balance_is_refused(self):
        response = self.client.post(
            reverse("destinations:wallet_move", args=[self.wallet.pk]), {"amount": "300,000", "action": "review"}
        )
        self.assertContains(response, "more than the wallet")

    def test_move_blocked_before_kyc(self):
        self.user.kyc_status = User.KYC_NOT_STARTED
        self.user.save()
        response = self.client.post(
            reverse("destinations:wallet_move", args=[self.wallet.pk]),
            {"amount": "1,000", "reference": "MOV-0123456789ABCDEF0123", "action": "confirm"},
        )
        self.assertRedirects(response, reverse("destinations:wallet_detail", args=[self.wallet.pk]))
        self.assertEqual(wallet_balance(self.wallet), 26100000)
        with self.assertRaises(MoveError):
            move_to_salary(self.wallet, 1000, "MOV-direct")  # the service refuses too, not just the page
