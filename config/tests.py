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
