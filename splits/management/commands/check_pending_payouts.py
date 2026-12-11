"""
python manage.py check_pending_payouts

Asks HePaid about every beneficiary payout still waiting and records the result (succeeded, or failed
with the money returned to the salary account). Safe to run any number of times.
"""
from django.core.management.base import BaseCommand

from splits.services import check_pending_payouts


class Command(BaseCommand):
    help = "Check every pending beneficiary payout with the payment provider."

    def handle(self, *args, **options):
        checked = check_pending_payouts()
        self.stdout.write(f"Checked {checked} pending payout(s).")
