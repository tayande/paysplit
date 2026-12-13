from decimal import Decimal
from unittest import mock

from django.test import TestCase, override_settings
from django.utils import timezone

from accounts.models import User
from destinations.models import Beneficiary
from destinations.services import create_wallet
from ledger.services import (
    balance_of,
    get_external_account,
    get_payouts_in_transit_account,
    get_salary_account,
    transfer,
)
from payments import services as payment_services
from payments.hepaid import HePaidProvider
from payments.models import SalaryAccount
from payments.provider import Credit, PaymentProvider, ProviderError, TransferResult

from . import services
from .models import SplitExecution, SplitItem, SplitRule

SALARY = 100_000_00  # ₦100,000 in kobo


class FakePayoutProvider(PaymentProvider):
    """Stands in for HePaid's transfers. `answer` is what every new transfer returns."""

    def __init__(self, answer=TransferResult.SUCCEEDED, unreachable=False):
        self.answer = answer
        self.unreachable = unreachable
        self.transfers = {}  # reference -> TransferResult, like HePaid's own records
        self.sent = []

    def get_transfer(self, reference):
        if self.unreachable:
            raise ProviderError("timeout")
        return self.transfers.get(reference)

    def send_transfer(self, reference, amount_kobo, bank_code, account_number, account_name, narration):
        if self.unreachable:
            raise ProviderError("timeout")
        self.sent.append((reference, amount_kobo, account_name))
        self.transfers[reference] = TransferResult(self.answer, "Account closed" if self.answer == "failed" else "")
        return self.transfers[reference]

    def parse_webhook(self, headers, raw_body):
        return HePaidProvider.parse_webhook(self, headers, raw_body)


class SplitTestCase(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            email="ada@example.com", password="Str0ng-pass-2026", first_name="Ada", last_name="Obi",
            email_verified_at=timezone.now(), kyc_status=User.KYC_APPROVED,
        )
        self.account = SalaryAccount.objects.create(
            user=self.user, provider="fake", reference="paysplit-test", status=SalaryAccount.ACTIVE,
            bank_name="Wema bank", account_number="4004277846",
        )
        self.savings = create_wallet(self.user, "Savings", "savings", "green")
        self.rent = create_wallet(self.user, "Rent", "rent", "orange")
        self.mum = Beneficiary.objects.create(
            user=self.user, name="Mum", bank_code="011", bank_name="First Bank",
            account_number="3000000001", account_name="GRACE OBI",
        )
        self.provider = FakePayoutProvider()

    def rule(self, destination, priority, fixed=None, percent=None, status=SplitRule.ACTIVE):
        return SplitRule.objects.create(
            user=self.user,
            name=f"Rule {priority}",
            wallet=destination if destination in (self.savings, self.rent) else None,
            beneficiary=destination if destination == self.mum else None,
            amount_type=SplitRule.FIXED if fixed is not None else SplitRule.PERCENTAGE,
            fixed_kobo=fixed,
            percent=Decimal(percent) if percent is not None else None,
            priority=priority,
            status=status,
        )

    def receive_salary(self, amount=SALARY, credit_id="cr_1"):
        """A salary arrives: recorded once in the ledger, then split straight away."""
        payment_services.record_credit(self.account, Credit(credit_id, amount, 0, "EMPLOYER", None), provider=self.provider)
        return self.account.credits.get(provider_credit_id=credit_id)

    def assert_ledger_balanced(self):
        # Every kobo is somewhere: the money that left External is all inside PaySplit or paid out
        inside = sum(balance_of(a) for a in [get_salary_account(self.user), self.savings.ledger_account,
                                             self.rent.ledger_account, get_payouts_in_transit_account()])
        self.assertEqual(inside + balance_of(get_external_account()), 0)


class EngineTests(SplitTestCase):
    def test_rules_paid_in_priority_order_and_remainder_stays(self):
        self.rule(self.savings, 2, percent="20")
        self.rule(self.rent, 1, fixed=30_000_00)
        self.receive_salary()
        execution = SplitExecution.objects.get()
        self.assertEqual([i.destination_name for i in execution.items.all()], ["Rent", "Savings"])
        self.assertEqual(balance_of(self.rent.ledger_account), 30_000_00)
        self.assertEqual(balance_of(self.savings.ledger_account), 20_000_00)  # 20% of the full salary
        self.assertEqual(balance_of(get_salary_account(self.user)), 50_000_00)  # the rest stays
        self.assertEqual(execution.status, SplitExecution.SUCCESSFUL)
        self.assert_ledger_balanced()

    def test_tie_on_priority_goes_to_the_older_rule(self):
        self.rule(self.rent, 1, fixed=70_000_00)
        self.rule(self.savings, 1, fixed=70_000_00)  # created second, so it is skipped
        self.receive_salary()
        rent, savings = SplitExecution.objects.get().items.all()
        self.assertEqual((rent.destination_name, rent.status), ("Rent", SplitItem.SUCCESSFUL))
        self.assertEqual((savings.status, savings.reason), (SplitItem.SKIPPED, "Skipped — Insufficient Funds: requested ₦70,000.00, only ₦30,000.00 available."))
        self.assertEqual(SplitExecution.objects.get().status, SplitExecution.PARTIAL)

    def test_a_rule_is_skipped_not_part_paid_and_later_smaller_rules_still_run(self):
        self.rule(self.rent, 1, fixed=90_000_00)
        self.rule(self.savings, 2, fixed=20_000_00)  # only 10,000 left: skipped
        self.rule(self.mum, 3, fixed=5_000_00)       # fits in what is left
        self.receive_salary()
        statuses = [i.status for i in SplitExecution.objects.get().items.all()]
        self.assertEqual(statuses, [SplitItem.SUCCESSFUL, SplitItem.SKIPPED, SplitItem.SUCCESSFUL])
        self.assertEqual(balance_of(self.savings.ledger_account), 0)

    def test_percentage_rounds_down_to_whole_kobo(self):
        self.rule(self.savings, 1, percent="33.33")
        self.receive_salary(amount=10001)  # 33.33% of 10,001 kobo is 3,333.33
        self.assertEqual(balance_of(self.savings.ledger_account), 3333)

    def test_draft_and_paused_rules_are_ignored(self):
        self.rule(self.savings, 1, fixed=1_000_00, status=SplitRule.DRAFT)
        self.rule(self.rent, 2, fixed=1_000_00, status=SplitRule.PAUSED)
        self.receive_salary()
        self.assertFalse(SplitExecution.objects.exists())  # nothing to run: the salary stays put
        self.assertEqual(balance_of(get_salary_account(self.user)), SALARY)

    def test_a_salary_is_split_only_once(self):
        self.rule(self.savings, 1, fixed=10_000_00)
        credit = self.receive_salary()
        again = services.split_salary(credit, provider=self.provider)  # e.g. Run Now after a webhook
        self.assertEqual(again, SplitExecution.objects.get())
        self.assertEqual(balance_of(self.savings.ledger_account), 10_000_00)

    def test_never_splits_more_than_is_in_the_salary_account(self):
        credit = self.receive_salary()  # no rules yet, so it is not split
        # Before Run Now, ₦50,000 of it has already left the salary account
        transfer(get_salary_account(self.user), self.rent.ledger_account, 50_000_00, "TEST-MOVE", "earlier move")
        self.assertEqual(services.available_for(credit), 50_000_00)
        self.rule(self.savings, 1, fixed=80_000_00)
        execution = services.split_salary(credit, SplitExecution.RUN_NOW, provider=self.provider)
        self.assertEqual(execution.items.get().status, SplitItem.SKIPPED)
        self.assertEqual(balance_of(get_salary_account(self.user)), 50_000_00)


class PayoutTests(SplitTestCase):
    def test_beneficiary_paid_through_payouts_in_transit(self):
        self.rule(self.mum, 1, fixed=25_000_00)
        self.receive_salary()
        item = SplitItem.objects.get()
        self.assertEqual(item.status, SplitItem.SUCCESSFUL)
        self.assertEqual(self.provider.sent, [(item.reference, 25_000_00, "GRACE OBI")])
        self.assertEqual(balance_of(get_payouts_in_transit_account()), 0)
        self.assertEqual(balance_of(get_salary_account(self.user)), 75_000_00)
        self.assert_ledger_balanced()

    def test_failed_payout_returns_the_money(self):
        self.provider.answer = TransferResult.FAILED
        self.rule(self.mum, 1, fixed=25_000_00)
        self.rule(self.savings, 2, fixed=10_000_00)
        self.receive_salary()
        item = SplitItem.objects.get(beneficiary=self.mum)
        self.assertEqual((item.status, item.reason), (SplitItem.FAILED, "Account closed"))
        self.assertEqual(balance_of(get_salary_account(self.user)), 90_000_00)  # 25,000 came back
        self.assertEqual(SplitExecution.objects.get().status, SplitExecution.PARTIAL)
        self.assert_ledger_balanced()

    def test_payout_waiting_for_the_bank_stays_pending_until_checked(self):
        self.provider.answer = TransferResult.PENDING
        self.rule(self.mum, 1, fixed=25_000_00)
        self.receive_salary()
        self.assertEqual(SplitExecution.objects.get().status, SplitExecution.PENDING)
        self.assertEqual(balance_of(get_payouts_in_transit_account()), 25_000_00)

        item = SplitItem.objects.get()
        self.provider.transfers[item.reference] = TransferResult(TransferResult.SUCCEEDED)  # the bank answers
        services.check_pending_payouts(self.provider)
        self.assertEqual(SplitItem.objects.get().status, SplitItem.SUCCESSFUL)
        self.assertEqual(SplitExecution.objects.get().status, SplitExecution.SUCCESSFUL)
        self.assertEqual(len(self.provider.sent), 1)  # checked, never sent again

    def test_timeout_never_pays_twice(self):
        self.provider.unreachable = True
        self.rule(self.mum, 1, fixed=25_000_00)
        self.receive_salary()
        self.assertEqual(SplitItem.objects.get().status, SplitItem.PENDING)  # we do not know yet

        self.provider.unreachable = False
        services.check_pending_payouts(self.provider)  # not found at HePaid: sent now, once
        services.check_pending_payouts(self.provider)  # found: only checked
        self.assertEqual(len(self.provider.sent), 1)
        self.assertEqual(SplitItem.objects.get().status, SplitItem.SUCCESSFUL)

    def test_reversed_after_success_returns_the_money(self):
        self.rule(self.mum, 1, fixed=25_000_00)
        self.receive_salary()
        item = SplitItem.objects.get()
        services.apply_transfer_result(item, TransferResult(TransferResult.REVERSED))
        services.apply_transfer_result(item, TransferResult(TransferResult.REVERSED))  # repeated webhook
        self.assertEqual(SplitItem.objects.get().status, SplitItem.FAILED)
        self.assertEqual(balance_of(get_salary_account(self.user)), SALARY)
        self.assert_ledger_balanced()

    def test_removed_beneficiary_is_skipped(self):
        self.rule(self.mum, 1, fixed=25_000_00)
        self.mum.archived_at = timezone.now()
        self.mum.save()
        self.receive_salary()
        self.assertEqual(SplitItem.objects.get().status, SplitItem.SKIPPED)
        self.assertEqual(self.provider.sent, [])


class PlanTests(SplitTestCase):
    def test_preview_moves_no_money(self):
        self.rule(self.savings, 1, percent="10")
        self.rule(self.rent, 2, fixed=95_000_00)
        plan, left = services.plan_split(self.user, SALARY, SALARY)
        self.assertEqual([(p.amount_kobo, p.will_pay) for p in plan], [(10_000_00, True), (95_000_00, False)])
        self.assertEqual(left, 90_000_00)
        self.assertEqual(balance_of(self.savings.ledger_account), 0)


@override_settings(HEPAID_SECRET_KEY="hp_test_sk_example", HEPAID_BASE_URL="https://hepaid.example/v1")
class HePaidTransferTests(TestCase):
    def response(self, status, body):
        response = mock.Mock(status_code=status)
        response.json.return_value = body
        return response

    @mock.patch("payments.hepaid.requests.request")
    def test_send_transfer_uses_the_reference_as_idempotency_key(self, request):
        request.return_value = self.response(201, {"success": True, "data": {"status": "Pending"}})
        result = HePaidProvider().send_transfer("SPL-1-2", 10000, "011", "3000000001", "GRACE OBI", "Rent")
        self.assertEqual(result.status, TransferResult.PENDING)
        self.assertEqual(request.call_args.kwargs["headers"]["Idempotency-Key"], "SPL-1-2")
        self.assertEqual(request.call_args.kwargs["json"]["recipient"]["accountName"], "GRACE OBI")

    @mock.patch("payments.hepaid.requests.request")
    def test_refused_transfer_is_failed(self, request):
        request.return_value = self.response(422, {"success": False, "error": {"message": "Insufficient balance"}})
        result = HePaidProvider().send_transfer("SPL-1-2", 10000, "011", "3000000001", "GRACE OBI", "Rent")
        self.assertEqual((result.status, result.failure_reason), (TransferResult.FAILED, "Insufficient balance"))

    @mock.patch("payments.hepaid.requests.request")
    def test_server_error_is_not_a_failure(self, request):
        request.return_value = self.response(502, {"success": False})
        with self.assertRaises(ProviderError):
            HePaidProvider().send_transfer("SPL-1-2", 10000, "011", "3000000001", "GRACE OBI", "Rent")

    @mock.patch("payments.hepaid.requests.request")
    def test_get_transfer(self, request):
        request.return_value = self.response(200, {"success": True, "data": {"status": "Succeeded"}})
        self.assertEqual(HePaidProvider().get_transfer("SPL-1-2").status, TransferResult.SUCCEEDED)
        request.return_value = self.response(404, {"success": False})
        self.assertIsNone(HePaidProvider().get_transfer("SPL-9-9"))


WEBHOOK_SECRET = "whsec_test_secret"


@override_settings(HEPAID_WEBHOOK_SECRET=WEBHOOK_SECRET)
class TransferWebhookTests(SplitTestCase):
    def post_event(self, body):
        import hashlib
        import hmac
        import json
        import time

        from django.urls import reverse

        raw = json.dumps(body).encode()
        t = str(int(time.time()))
        signature = hmac.new(WEBHOOK_SECRET.encode(), f"{t}.".encode() + raw, hashlib.sha256).hexdigest()
        with mock.patch("payments.views.get_provider", lambda: self.provider):
            return self.client.post(reverse("payments:hepaid_webhook"), raw, content_type="application/json",
                                    HTTP_HEPAID_SIGNATURE=f"t={t},v1={signature}")

    def test_transfer_webhook_records_the_result_from_hepaid(self):
        self.provider.answer = TransferResult.PENDING
        self.rule(self.mum, 1, fixed=25_000_00)
        self.receive_salary()
        item = SplitItem.objects.get()
        self.provider.transfers[item.reference] = TransferResult(TransferResult.SUCCEEDED)

        body = {"id": "evt_1", "type": "transfer.succeeded", "data": {"transfer": {"reference": item.reference}}}
        self.assertEqual(self.post_event(body).status_code, 200)
        self.assertEqual(SplitItem.objects.get().status, SplitItem.SUCCESSFUL)
        self.assertEqual(len(self.provider.sent), 1)


class RulePageTests(SplitTestCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.user)

    def post_rule(self, **fields):
        from django.urls import reverse

        data = {"name": "Rent", "priority": "1", "destination_type": "wallet", "wallet": self.rent.pk,
                "amount_type": "fixed", "value": "30,000", "action": "activate"}
        data.update(fields)
        return self.client.post(reverse("splits:rule_create"), data)

    def test_create_active_rule(self):
        response = self.post_rule()
        self.assertRedirects(response, "/split-rules/")
        rule = SplitRule.objects.get()
        self.assertEqual((rule.status, rule.fixed_kobo, rule.wallet), (SplitRule.ACTIVE, 30_000_00, self.rent))

    def test_save_as_draft(self):
        self.post_rule(action="draft")
        self.assertEqual(SplitRule.objects.get().status, SplitRule.DRAFT)

    def test_one_rule_per_destination(self):
        self.post_rule()
        response = self.post_rule(name="Rent again")
        self.assertEqual(SplitRule.objects.count(), 1)
        self.assertContains(response, "already has a split rule")

    def test_active_percentages_cannot_pass_100(self):
        self.post_rule(amount_type="percentage", value="70")
        response = self.post_rule(name="Mum", destination_type="beneficiary", beneficiary=self.mum.pk,
                                  amount_type="percentage", value="40")
        self.assertContains(response, "cannot pass 100%")
        self.post_rule(name="Mum", destination_type="beneficiary", beneficiary=self.mum.pk,
                       amount_type="percentage", value="40", action="draft")  # a draft may: it pays nothing
        self.assertEqual(SplitRule.objects.count(), 2)

    def test_bad_percentage(self):
        response = self.post_rule(amount_type="percentage", value="12.345")
        self.assertContains(response, "at most 2 decimal places")

    def test_someone_elses_wallet_cannot_be_chosen(self):
        other = User.objects.create_user(email="bo@example.com", password="Str0ng-pass-2026", first_name="Bo", last_name="K")
        their_wallet = create_wallet(other, "Theirs", "savings", "green")
        self.post_rule(wallet=their_wallet.pk)
        self.assertFalse(SplitRule.objects.exists())

    def test_someone_elses_rule_is_404(self):
        other = User.objects.create_user(email="bo@example.com", password="Str0ng-pass-2026", first_name="Bo", last_name="K")
        wallet = create_wallet(other, "Theirs", "savings", "green")
        rule = SplitRule.objects.create(user=other, name="X", wallet=wallet, amount_type="fixed", fixed_kobo=100, priority=1)
        self.assertEqual(self.client.get(f"/split-rules/{rule.pk}/edit/").status_code, 404)
        self.assertEqual(self.client.post(f"/split-rules/{rule.pk}/delete/").status_code, 404)

    def test_pause_and_activate(self):
        self.post_rule()
        rule = SplitRule.objects.get()
        self.client.post(f"/split-rules/{rule.pk}/toggle/")
        self.assertEqual(SplitRule.objects.get().status, SplitRule.PAUSED)
        self.client.post(f"/split-rules/{rule.pk}/toggle/")
        self.assertEqual(SplitRule.objects.get().status, SplitRule.ACTIVE)

    def test_delete_keeps_history(self):
        self.rule(self.savings, 1, fixed=10_000_00)
        self.receive_salary()
        rule = SplitRule.objects.get()
        self.client.post(f"/split-rules/{rule.pk}/delete/")
        self.assertFalse(SplitRule.objects.exists())
        self.assertEqual(SplitItem.objects.get().destination_name, "Savings")

    def test_run_now_preview_then_split(self):
        self.receive_salary()  # no rules yet: not split
        self.rule(self.savings, 1, fixed=10_000_00)
        response = self.client.get("/split-rules/run-now/")
        self.assertContains(response, "Split Now")
        self.assertEqual(balance_of(self.savings.ledger_account), 0)  # the preview moves nothing
        with mock.patch("splits.services.get_provider", lambda: self.provider):
            response = self.client.post("/split-rules/run-now/")
        execution = SplitExecution.objects.get()
        self.assertRedirects(response, f"/split-rules/history/{execution.pk}/")
        self.assertEqual(execution.trigger, SplitExecution.RUN_NOW)
        self.assertEqual(balance_of(self.savings.ledger_account), 10_000_00)

    def test_pages_render(self):
        self.rule(self.savings, 1, percent="20")
        self.receive_salary()
        execution = SplitExecution.objects.get()
        for url in ["/split-rules/", "/split-rules/new/", "/split-rules/history/", f"/split-rules/history/{execution.pk}/"]:
            self.assertEqual(self.client.get(url).status_code, 200, url)
        self.assertContains(self.client.get("/split-rules/"), "20% of Salary")

    def test_check_payouts_button(self):
        self.provider.answer = TransferResult.PENDING
        self.rule(self.mum, 1, fixed=25_000_00)
        self.receive_salary()
        execution = SplitExecution.objects.get()
        self.provider.transfers[SplitItem.objects.get().reference] = TransferResult(TransferResult.SUCCEEDED)
        with mock.patch("splits.services.get_provider", lambda: self.provider):
            self.client.post(f"/split-rules/history/{execution.pk}/check/")
        self.assertEqual(SplitExecution.objects.get().status, SplitExecution.SUCCESSFUL)


class RuleReviewAndActivationTests(RulePageTests):
    """FR-06 / FR-16 / FR-17: review before activation, verification required, drafts, rule details."""

    def test_review_step_shows_the_rule_and_saves_nothing(self):
        response = self.post_rule(action="review")
        self.assertContains(response, "Review your split rule")
        self.assertContains(response, "Confirm and Activate")
        for text in ("Rent", "Fixed amount", "₦30,000", "Priority"):
            self.assertContains(response, text)
        self.assertFalse(SplitRule.objects.exists())

    def test_back_to_edit_keeps_the_answers(self):
        response = self.post_rule(action="edit")
        self.assertContains(response, "Create Split Rule")
        self.assertContains(response, 'value="Rent"')
        self.assertFalse(SplitRule.objects.exists())

    def test_unverified_user_cannot_activate_even_directly(self):
        self.user.kyc_status = "in_progress"
        self.user.save()
        for action in ("review", "activate"):
            response = self.post_rule(action=action)
            self.assertContains(response, "unlocks after your identity verification")
        self.assertFalse(SplitRule.objects.exists())
        self.post_rule(action="draft")  # drafts are still allowed
        rule = SplitRule.objects.get()
        self.assertEqual(rule.status, SplitRule.DRAFT)
        self.client.post(f"/split-rules/{rule.pk}/activate/")
        self.client.post(f"/split-rules/{rule.pk}/toggle/")
        self.assertEqual(SplitRule.objects.get().status, SplitRule.DRAFT)

    def test_unverified_user_cannot_resume_a_paused_rule(self):
        rule = self.rule(self.savings, 1, fixed=10_000_00, status=SplitRule.PAUSED)
        self.user.kyc_status = "rejected"
        self.user.save()
        self.client.post(f"/split-rules/{rule.pk}/toggle/")
        self.assertEqual(SplitRule.objects.get().status, SplitRule.PAUSED)

    def test_a_draft_goes_through_review_before_activating(self):
        self.post_rule(action="draft")
        rule = SplitRule.objects.get()
        response = self.client.post(f"/split-rules/{rule.pk}/toggle/")
        self.assertRedirects(response, f"/split-rules/{rule.pk}/activate/", fetch_redirect_response=False)
        self.assertContains(self.client.get(f"/split-rules/{rule.pk}/activate/"), "Review your split rule")
        self.assertEqual(SplitRule.objects.get().status, SplitRule.DRAFT)
        self.client.post(f"/split-rules/{rule.pk}/activate/")
        self.assertEqual(SplitRule.objects.get().status, SplitRule.ACTIVE)

    def test_draft_filter(self):
        self.post_rule(action="draft")
        self.rule(self.savings, 2, fixed=10_000_00)
        response = self.client.get("/split-rules/", {"status": "draft"})
        self.assertContains(response, "Rent")
        self.assertNotContains(response, ">Savings<")

    def test_rule_detail_shows_configuration_and_runs(self):
        rule = self.rule(self.savings, 1, fixed=10_000_00)
        self.receive_salary()
        response = self.client.get(f"/split-rules/{rule.pk}/")
        self.assertContains(response, "Configuration")
        self.assertContains(response, "Execution history")
        self.assertContains(response, "₦10,000")
        self.assertContains(response, "View split")  # it ran once


class SplitTotalsAndTimingTests(SplitTestCase):
    """FR-19 / FR-20 / FR-08 / FR-21."""

    def test_history_totals_wallets_beneficiaries_and_remaining(self):
        self.rule(self.savings, 1, fixed=10_000_00)
        self.rule(self.mum, 2, fixed=20_000_00)
        self.receive_salary()  # the fixture salary
        execution = SplitExecution.objects.get()
        totals = services.execution_totals(execution)
        self.assertEqual((totals["to_wallets"], totals["to_beneficiaries"]), (10_000_00, 20_000_00))
        self.assertEqual(totals["remaining"], execution.salary_kobo - 30_000_00)
        self.client.force_login(self.user)
        response = self.client.get("/split-rules/history/")
        for column in ("To wallets", "To beneficiaries", "Remaining"):
            self.assertContains(response, column)

    def test_expected_date_and_awaited_salary(self):
        from datetime import date, datetime

        from django.utils import timezone as tz

        self.user.payday_day = 25
        self.user.date_joined = tz.make_aware(datetime(2026, 11, 1))
        self.user.save()
        timing = services.salary_timing(self.user, date(2026, 12, 13))
        self.assertEqual(timing["next_date"], date(2026, 12, 25))
        self.assertEqual(timing["last_expected"], date(2026, 11, 25))
        self.assertTrue(timing["awaited"])  # 25 Nov passed with no salary (the fixture has none yet)

    def test_not_awaited_once_salary_arrives_or_before_joining(self):
        from datetime import date

        self.user.payday_day = 25
        self.user.save()
        self.receive_salary()
        today = timezone.localdate()
        self.assertFalse(services.salary_timing(self.user, today)["awaited"])

    def test_dashboard_offers_run_now_for_unsplit_salary(self):
        self.receive_salary()  # no rules yet, so it is not split
        self.user.setup_completed_at = timezone.now()
        self.user.save()
        self.client.force_login(self.user)
        self.assertNotContains(self.client.get("/dashboard/"), 'href="/split-rules/run-now/"')
        self.rule(self.savings, 1, fixed=10_000_00)
        self.assertContains(self.client.get("/dashboard/"), 'href="/split-rules/run-now/"')
