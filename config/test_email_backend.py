"""Tests for Brevo's HTTPS transactional email backend."""
from unittest.mock import Mock, patch

import requests
from django.core.mail import EmailMultiAlternatives
from django.test import SimpleTestCase, override_settings

from config.email_backend import BREVO_EMAIL_URL, BrevoEmailBackend


class BrevoEmailBackendTests(SimpleTestCase):
    @override_settings(BREVO_API_KEY="test-api-key", DEFAULT_FROM_EMAIL="PaySplit <sender@example.com>")
    @patch("config.email_backend.requests.post")
    def test_sends_text_and_html_email_to_brevo_over_https(self, post):
        post.return_value = Mock(status_code=201)
        message = EmailMultiAlternatives(
            "Welcome",
            "Plain text body",
            None,
            ["Ada Obi <ada@example.com>"],
        )
        message.attach_alternative("<p>HTML body</p>", "text/html")
        message.reply_to = ["Support <support@example.com>"]

        sent = BrevoEmailBackend().send_messages([message])

        self.assertEqual(sent, 1)
        post.assert_called_once()
        args, kwargs = post.call_args
        self.assertEqual(args[0], BREVO_EMAIL_URL)
        self.assertEqual(kwargs["headers"]["api-key"], "test-api-key")
        self.assertEqual(kwargs["timeout"], (5, 20))
        self.assertEqual(kwargs["json"]["sender"], {"name": "PaySplit", "email": "sender@example.com"})
        self.assertEqual(kwargs["json"]["to"], [{"name": "Ada Obi", "email": "ada@example.com"}])
        self.assertEqual(kwargs["json"]["textContent"], "Plain text body")
        self.assertEqual(kwargs["json"]["htmlContent"], "<p>HTML body</p>")
        self.assertEqual(kwargs["json"]["replyTo"], {"name": "Support", "email": "support@example.com"})

    @override_settings(BREVO_API_KEY="")
    @patch("config.email_backend.requests.post")
    def test_missing_api_key_logs_and_returns_zero_without_request(self, post):
        message = EmailMultiAlternatives("Welcome", "Body", "sender@example.com", ["ada@example.com"])
        with self.assertLogs("config.email_backend", level="ERROR"):
            sent = BrevoEmailBackend().send_messages([message])

        self.assertEqual(sent, 0)
        post.assert_not_called()

    @override_settings(BREVO_API_KEY="test-api-key")
    @patch("config.email_backend.requests.post")
    def test_api_failure_logs_and_returns_zero_without_raising(self, post):
        post.side_effect = requests.ConnectionError("connection timed out")
        message = EmailMultiAlternatives("Welcome", "Body", "sender@example.com", ["ada@example.com"])

        with self.assertLogs("config.email_backend", level="WARNING") as captured:
            sent = BrevoEmailBackend().send_messages([message])

        self.assertEqual(sent, 0)
        self.assertIn("Brevo email delivery failed", captured.output[0])
