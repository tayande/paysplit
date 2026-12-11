"""
python manage.py run_scheduled_jobs

Runs the hourly jobs: reconcile salary accounts, check pending payouts, upcoming-split reminders and
monthly summaries. Safe to run any number of times.
"""
from django.core.management.base import BaseCommand

from notifications.services import run_scheduled_jobs


class Command(BaseCommand):
    help = "Run the scheduled jobs once."

    def handle(self, *args, **options):
        self.stdout.write(str(run_scheduled_jobs()))
