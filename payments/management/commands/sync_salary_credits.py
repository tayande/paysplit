"""
python manage.py sync_salary_credits

Reconciles every active salary account with the payment provider and records any payment not yet
in the ledger. Safe to run any number of times: each payment is recorded once.
"""
from django.core.management.base import BaseCommand

from payments import get_provider
from payments.models import SalaryAccount
from payments.provider import ProviderError
from payments.services import sync_salary_credits


class Command(BaseCommand):
    help = "Check every active salary account for new salary payments and record them."

    def handle(self, *args, **options):
        provider = get_provider()
        total = failed = 0
        for account in SalaryAccount.objects.filter(status=SalaryAccount.ACTIVE):
            try:
                total += sync_salary_credits(account, provider)
            except ProviderError as error:
                failed += 1
                self.stderr.write(f"{account.reference}: {error}")
        self.stdout.write(f"Recorded {total} new payment(s); {failed} account(s) could not be checked.")
