"""Structured logging: JSON lines, request ids, and no sensitive data in logs (scope §6)."""
import json
import logging

from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from config.logging import JsonFormatter, RequestContextFilter, mask


class MaskTests(SimpleTestCase):
    def test_personal_data_and_secrets_are_hidden(self):
        text = mask(
            "BVN 22222222222 account 4007609167 phone +2348034567890 email ada.obi@example.com "
            "key hp_test_sk_abc123XYZ Bearer eyJhbGciOi password=Hunter2"
        )
        for secret in ("22222222222", "4007609167", "+2348034567890", "ada.obi@", "abc123XYZ", "eyJhbGciOi", "Hunter2"):
            self.assertNotIn(secret, text)
        self.assertIn("******9167", text)  # enough left to tell accounts apart
        self.assertIn("a***@example.com", text)

    def test_ordinary_text_is_left_alone(self):
        self.assertEqual(mask("Salary split finished: 3 rules, ₦250,000.00"), "Salary split finished: 3 rules, ₦250,000.00")


class JsonFormatterTests(SimpleTestCase):
    def test_each_line_is_json_with_masked_message(self):
        record = logging.LogRecord("payments", logging.WARNING, __file__, 1, "Lookup failed for %s", ("4007609167",), None)
        RequestContextFilter().filter(record)
        line = json.loads(JsonFormatter().format(record))
        self.assertEqual(line["level"], "WARNING")
        self.assertEqual(line["logger"], "payments")
        self.assertEqual(line["message"], "Lookup failed for ******9167")
        self.assertIn("time", line)


class RequestIdTests(TestCase):
    def test_every_response_carries_a_request_id(self):
        response = self.client.get(reverse("accounts:login"))
        self.assertEqual(len(response["X-Request-ID"]), 16)

    def test_log_lines_carry_the_request_id_and_user(self):
        from accounts.models import User
        user = User.objects.create_user(email="ada@example.com", password="Str0ng-pass-2026", first_name="Ada", last_name="Obi")
        self.client.force_login(user)

        captured = []

        class Capture(logging.Handler):
            def emit(self, record):
                captured.append(record)

        handler = Capture()
        handler.addFilter(RequestContextFilter())
        logger = logging.getLogger("audit")
        logger.addHandler(handler)
        old_level = logger.level
        logger.setLevel(logging.INFO)  # test runs keep logging quiet; switch it on here
        try:
            response = self.client.post(reverse("accounts:logout"))  # signed in: this request has the user id
            self.client.post(reverse("accounts:login"), {"email": "ada@example.com", "password": "wrong"})
        finally:
            logger.removeHandler(handler)
            logger.setLevel(old_level)
        failed = [r for r in captured if "Sign-in failed" in r.getMessage()]
        self.assertTrue(failed)
        self.assertEqual(len(failed[0].request_id), 16)
        self.assertNotIn("ada@example.com", JsonFormatter().format(failed[0]))  # email masked in the log line
        self.assertTrue(response["X-Request-ID"])


class SentryPrivacyTests(SimpleTestCase):
    def test_error_text_is_masked_before_sending(self):
        from config.sentry import scrub

        event = {
            "exception": {"values": [{"type": "ValueError", "value": "Bad BVN 22222222222 for ada@example.com"}]},
            "logentry": {"message": "Payout to 4007609167 failed", "params": ["4007609167"]},
        }
        cleaned = scrub(event, {})
        self.assertNotIn("22222222222", cleaned["exception"]["values"][0]["value"])
        self.assertNotIn("ada@example.com", cleaned["exception"]["values"][0]["value"])
        self.assertEqual(cleaned["logentry"]["message"], "Payout to ******9167 failed")
        self.assertNotIn("params", cleaned["logentry"])

    def test_nothing_personal_is_collected_automatically(self):
        from config.sentry import PRIVATE_DATA_COLLECTION

        self.assertFalse(PRIVATE_DATA_COLLECTION["user_info"])
        self.assertEqual(PRIVATE_DATA_COLLECTION["http_bodies"], [])
        self.assertFalse(PRIVATE_DATA_COLLECTION["stack_frame_variables"])

    def test_test_command_explains_when_sentry_is_off(self):
        from django.core.management import CommandError, call_command
        from django.test import override_settings

        with override_settings(SENTRY_DSN=""):
            with self.assertRaisesMessage(CommandError, "SENTRY_DSN is not set"):
                call_command("sentry_test")


class RateLimitTests(TestCase):
    """Sign-up and forgot password are limited per connection, with counts kept in the shared cache (scope §6)."""

    def test_signup_is_refused_after_5_attempts_an_hour(self):
        for _ in range(5):
            response = self.client.post(reverse("accounts:signup"), {"email": "not-an-email"})
            self.assertEqual(response.status_code, 200)  # the form's own errors, not the limit
        response = self.client.post(reverse("accounts:signup"), {"email": "not-an-email"})
        self.assertEqual(response.status_code, 429)
        self.assertContains(response, "Too many sign-ups", status_code=429)
        self.assertEqual(self.client.get(reverse("accounts:signup")).status_code, 200)  # viewing is never limited

    def test_password_reset_is_refused_after_5_requests_an_hour(self):
        for _ in range(5):
            self.client.post(reverse("accounts:password_reset"), {"email": "someone@example.com"})
        response = self.client.post(reverse("accounts:password_reset"), {"email": "someone@example.com"})
        self.assertContains(response, "Too many password reset requests", status_code=429)

    def test_staff_reset_has_the_same_limit(self):
        for _ in range(5):
            self.client.post(reverse("staff:password_reset"), {"email": "x@example.com"})
        self.assertEqual(self.client.post(reverse("staff:password_reset"), {"email": "x@example.com"}).status_code, 429)

    def test_limits_are_per_connection(self):
        for _ in range(6):
            self.client.post(reverse("accounts:signup"), {"email": "x"}, REMOTE_ADDR="10.0.0.1")
        response = self.client.post(reverse("accounts:signup"), {"email": "x"}, REMOTE_ADDR="10.0.0.2")
        self.assertEqual(response.status_code, 200)

    def test_render_proxy_address_is_used(self):
        from django.test import RequestFactory

        from config.ratelimit import client_ip

        request = RequestFactory().get("/", HTTP_X_FORWARDED_FOR="1.2.3.4, 41.58.10.20", REMOTE_ADDR="10.0.0.9")
        self.assertEqual(client_ip(request), "41.58.10.20")  # the address Render's proxy saw, not a faked one

    def test_counts_live_in_the_shared_database_cache(self):
        from django.conf import settings

        self.assertEqual(settings.CACHES["default"]["BACKEND"], "django.core.cache.backends.db.DatabaseCache")


class ErrorPageTests(TestCase):
    """Branded error pages that never show internal details (scope §6 "All UI states")."""

    def test_404_page(self):
        response = self.client.get("/this-page-does-not-exist/")
        self.assertContains(response, "We couldn't find that page", status_code=404)
        self.assertContains(response, "Go to PaySplit", status_code=404)

    def test_500_page_shows_only_the_request_id(self):
        from django.test import RequestFactory

        from config import logging as app_logging
        from config.views import server_error

        token = app_logging._request_id.set("abc123def4567890")
        try:
            response = server_error(RequestFactory().get("/"))
        finally:
            app_logging._request_id.reset(token)
        self.assertEqual(response.status_code, 500)
        content = response.content.decode()
        self.assertIn("Something went wrong on our side", content)
        self.assertIn("abc123def4567890", content)
        self.assertNotIn("Traceback", content)

    def test_expired_session_page(self):
        from django.test import Client

        response = Client(enforce_csrf_checks=True).post(reverse("accounts:login"), {"email": "a@b.co", "password": "x"})
        self.assertContains(response, "Your session expired", status_code=403)

    def test_500_handler_is_wired(self):
        from config import urls

        self.assertEqual(urls.handler500, "config.views.server_error")


class ApiDocumentationTests(TestCase):
    """Scope: "the API documented (OpenAPI)". The document is served, and every path in it really exists."""

    def test_openapi_document_is_served(self):
        response = self.client.get("/api/openapi.yaml")
        self.assertEqual(response.status_code, 200)
        self.assertIn("openapi: 3.1.0", b"".join(response.streaming_content).decode())

    def test_docs_page(self):
        self.assertContains(self.client.get("/api/docs/"), "/api/openapi.yaml")

    def test_every_documented_path_exists(self):
        import re

        from django.urls import Resolver404, resolve

        from config.views import OPENAPI_FILE

        paths = re.findall(r"^  (/\S*):$", OPENAPI_FILE.read_text(), flags=re.MULTILINE)
        self.assertGreaterEqual(len(paths), 8)
        for path in paths:
            with self.subTest(path=path):
                try:
                    resolve(path.replace("{reference}", "SAL-1"))
                except Resolver404:
                    self.fail(f"{path} is in the OpenAPI document but not in the URLs")


class LandingAndFaviconTests(TestCase):
    """Issue #46: the landing page matches Figma (one Get Started, store badges) and every page has the PaySplit icon."""

    def test_landing_has_one_get_started_and_the_store_badges(self):
        page = self.client.get("/").content.decode()
        self.assertEqual(page.count("Get Started"), 1)
        self.assertIn('aria-label="App Store"', page)
        self.assertIn('aria-label="Google Play"', page)
        self.assertIn("Mobile app coming soon", page)

    def test_badges_are_not_links(self):
        page = self.client.get("/").content.decode()
        self.assertNotIn("apps.apple.com", page)
        self.assertNotIn("play.google.com", page)

    def test_every_page_has_the_favicon(self):
        for path in ["/", "/accounts/login/", "/staff/login/", "/api/docs/"]:
            with self.subTest(path=path):
                self.assertContains(self.client.get(path), "img/favicon.svg")

    def test_favicon_ico_address(self):
        response = self.client.get("/favicon.ico")
        self.assertEqual(response.status_code, 301)
        self.assertIn("img/favicon.ico", response["Location"])
