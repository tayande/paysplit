from django.contrib.auth import get_user_model
from django.db import IntegrityError
from django.test import TestCase

User = get_user_model()


class UserModelTests(TestCase):
    def test_create_user_uses_lowercase_email_and_hashes_password(self):
        user = User.objects.create_user(
            email="David@Example.COM", password="S3cure!pass", first_name="David", last_name="Ayande"
        )
        self.assertEqual(user.email, "david@example.com")
        self.assertNotEqual(user.password, "S3cure!pass")  # stored as a hash
        self.assertTrue(user.check_password("S3cure!pass"))
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_email_verified)

    def test_create_user_requires_email(self):
        with self.assertRaises(ValueError):
            User.objects.create_user(email="", password="S3cure!pass")

    def test_create_superuser_sets_staff_flags(self):
        admin = User.objects.create_superuser(
            email="admin@paysplit.test", password="S3cure!pass", first_name="Ada", last_name="Admin"
        )
        self.assertTrue(admin.is_staff)
        self.assertTrue(admin.is_superuser)

    def test_email_is_unique_regardless_of_case(self):
        User.objects.create_user(email="peace@example.com", password="S3cure!pass")
        with self.assertRaises(IntegrityError):
            User.objects.create_user(email="Peace@Example.com", password="S3cure!pass")