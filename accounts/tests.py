import re
from datetime import timedelta

from django.core import mail
from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .models import EmailVerificationCode, User

PASSWORD = "Str0ng-pass-2026"


class UserModelTests(TestCase):
    def test_email_is_lowercased_and_password_hashed(self):
        user = User.objects.create_user(email="David@Example.COM", password=PASSWORD, first_name="David", last_name="T")
        self.assertEqual(user.email, "david@example.com")
        self.assertNotEqual(user.password, PASSWORD)
        self.assertTrue(user.check_password(PASSWORD))

    def test_email_is_required(self):
        with self.assertRaises(ValueError):
            User.objects.create_user(email="", password=PASSWORD)

    def test_create_superuser_sets_flags(self):
        admin = User.objects.create_superuser(email="admin@example.com", password=PASSWORD)
        self.assertTrue(admin.is_staff)
        self.assertTrue(admin.is_superuser)

    def test_email_is_unique_case_insensitive(self):
        User.objects.create_user(email="same@example.com", password=PASSWORD)
        with self.assertRaises(IntegrityError), transaction.atomic():
            User.objects.create_user(email="SAME@example.com", password=PASSWORD)


class AuthFlowTests(TestCase):
    def setUp(self):
        cache.clear()

    def sign_up(self, **overrides):
        data = {
            "first_name": "David",
            "last_name": "Tayande",
            "email": "david@example.com",
            "password1": PASSWORD,
            "password2": PASSWORD,
        }
        data.update(overrides)
        return self.client.post(reverse("accounts:signup"), data)

    def code_from_last_email(self):
        return re.search(r"\b(\d{6})\b", mail.outbox[-1].body).group(1)

    def post_code(self, code):
        return self.client.post(reverse("accounts:verify_email"), {"digit": list(code)})

    def test_signup_creates_unverified_user_and_emails_a_code(self):
        response = self.sign_up()
        self.assertRedirects(response, reverse("accounts:verify_email"))
        user = User.objects.get(email="david@example.com")
        self.assertFalse(user.is_email_verified)
        self.assertEqual(len(mail.outbox), 1)
        code = self.code_from_last_email()
        stored = EmailVerificationCode.objects.get(user=user)
        self.assertNotEqual(stored.code_hash, code)  # only the hash is stored

    def test_signup_rejects_mismatched_passwords(self):
        response = self.sign_up(password2="Different-pass-2026")
        self.assertEqual(response.status_code, 200)
        self.assertFalse(User.objects.filter(email="david@example.com").exists())

    def test_correct_code_verifies_and_logs_in(self):
        self.sign_up()
        response = self.post_code(self.code_from_last_email())
        self.assertRedirects(response, reverse("accounts:welcome"))
        self.assertTrue(User.objects.get(email="david@example.com").is_email_verified)

    def test_code_is_single_use(self):
        self.sign_up()
        code = self.code_from_last_email()
        self.post_code(code)
        self.client.post(reverse("accounts:logout"))
        record = EmailVerificationCode.objects.get()
        self.assertIsNotNone(record.used_at)

    def test_five_wrong_attempts_kill_the_code(self):
        self.sign_up()
        code = self.code_from_last_email()
        wrong = "000000" if code != "000000" else "111111"
        for _ in range(5):
            self.post_code(wrong)
        response = self.post_code(code)
        self.assertContains(response, "Too many wrong attempts")
        self.assertFalse(User.objects.get(email="david@example.com").is_email_verified)

    def test_expired_code_is_rejected(self):
        self.sign_up()
        code = self.code_from_last_email()
        EmailVerificationCode.objects.update(expires_at=timezone.now() - timedelta(minutes=1))
        response = self.post_code(code)
        self.assertContains(response, "This code has expired")

    def test_resend_is_rate_limited(self):
        self.sign_up()
        self.client.post(reverse("accounts:resend_code"))
        self.assertEqual(len(mail.outbox), 1)  # second code blocked by the 60-second cooldown

    def test_unverified_login_goes_to_verify(self):
        User.objects.create_user(email="new@example.com", password=PASSWORD, first_name="New")
        response = self.client.post(reverse("accounts:login"), {"email": "new@example.com", "password": PASSWORD})
        self.assertRedirects(response, reverse("accounts:verify_email"))

    def make_verified_user(self):
        user = User.objects.create_user(email="ok@example.com", password=PASSWORD, first_name="Ok")
        user.email_verified_at = timezone.now()
        user.save()
        return user

    def test_verified_login_without_remember_ends_with_browser(self):
        self.make_verified_user()
        response = self.client.post(reverse("accounts:login"), {"email": "OK@example.com", "password": PASSWORD})
        self.assertRedirects(response, reverse("accounts:welcome"))
        self.assertTrue(self.client.session.get_expire_at_browser_close())

    def test_remember_me_keeps_session_for_30_days(self):
        self.make_verified_user()
        self.client.post(reverse("accounts:login"), {"email": "ok@example.com", "password": PASSWORD, "remember": "on"})
        self.assertFalse(self.client.session.get_expire_at_browser_close())
        self.assertEqual(self.client.session.get_expiry_age(), 30 * 24 * 60 * 60)

    def test_login_locks_after_five_failures(self):
        self.make_verified_user()
        for _ in range(5):
            self.client.post(reverse("accounts:login"), {"email": "ok@example.com", "password": "wrong-pass"})
        response = self.client.post(reverse("accounts:login"), {"email": "ok@example.com", "password": PASSWORD})
        self.assertContains(response, "Too many failed attempts")

    def test_welcome_requires_login(self):
        response = self.client.get(reverse("accounts:welcome"))
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.url.startswith(reverse("accounts:login")))

    def test_password_reset_does_not_reveal_unknown_email(self):
        response = self.client.post(reverse("accounts:password_reset"), {"email": "nobody@example.com"})
        self.assertRedirects(response, reverse("accounts:password_reset_done"))
        self.assertEqual(len(mail.outbox), 0)

    def test_password_reset_emails_existing_user(self):
        self.make_verified_user()
        self.client.post(reverse("accounts:password_reset"), {"email": "ok@example.com"})
        self.assertEqual(len(mail.outbox), 1)