"""
Send one test error to Sentry, to check the SENTRY_DSN setting:  python manage.py sentry_test
On Render: Shell tab, then the same command. The error appears in Sentry within a minute.
"""
import sentry_sdk
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Send a test error to Sentry to check that error tracking works."

    def handle(self, *args, **options):
        if not settings.SENTRY_DSN:
            raise CommandError("SENTRY_DSN is not set, so error tracking is off. Add it to .env (or Render) first.")
        try:
            raise RuntimeError("PaySplit Sentry test: error tracking works (account 4007609167 must show masked)")
        except RuntimeError as error:
            event_id = sentry_sdk.capture_exception(error)
        sentry_sdk.flush(timeout=10)  # send it now, before the command ends
        self.stdout.write(self.style.SUCCESS(f"Test error sent to Sentry (event id {event_id}). Check your Sentry Issues page."))
