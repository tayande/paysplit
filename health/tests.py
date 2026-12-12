"""Health check: 200 when the app and database work, 503 when the database does not (scope §6)."""
from unittest import mock

from django.test import TestCase
from django.urls import reverse


class HealthTests(TestCase):
    def test_ok_when_the_database_answers(self):
        response = self.client.get(reverse("health:check"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok", "database": "ok"})
        self.assertIn("no-cache", response["Cache-Control"])  # always a fresh answer

    def test_503_when_the_database_is_down(self):
        with mock.patch("health.views.connection.cursor", side_effect=Exception("connection refused")):
            response = self.client.get(reverse("health:check"))
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["database"], "error")
        self.assertNotIn("refused", response.content.decode())  # no internal details are shown

    def test_open_without_signing_in_and_get_only(self):
        self.assertEqual(self.client.get(reverse("health:check")).status_code, 200)
        self.assertEqual(self.client.post(reverse("health:check")).status_code, 405)
