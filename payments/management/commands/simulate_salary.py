"""
python manage.py simulate_salary user@example.com 250000

Sandbox only: records a test salary payment (amount in naira) into that user's salary account,
as if their employer had paid it. Refused when PaySplit runs with live payment keys.
"""
from django.core.management.base import BaseCommand, CommandError

from ledger.money import format_naira, naira_to_kobo
from payments.models import SalaryAccount
from payments.services import SandboxOnly, simulate_salary_credit


class Command(BaseCommand):
    help = "Sandbox only: simulate a salary payment into a user's salary account."

    def add_arguments(self, parser):
        parser.add_argument("email")
        parser.add_argument("amount", help="Amount in naira, e.g. 250000 or 250000.50")

    def handle(self, *args, **options):
        account = SalaryAccount.objects.filter(user__email__iexact=options["email"]).first()
        if account is None:
            raise CommandError("That user has no salary account.")
        try:
            credit = simulate_salary_credit(account, naira_to_kobo(options["amount"]))
        except (SandboxOnly, ValueError) as error:
            raise CommandError(str(error))
        self.stdout.write(
            f"Recorded a simulated salary of {format_naira(credit.amount_kobo)} for {options['email']} "
            f"(ledger reference {credit.ledger_transaction.reference})."
        )
