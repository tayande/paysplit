from datetime import timedelta

from django.conf import settings
from django.contrib.auth.models import AbstractUser, BaseUserManager
from django.db import models
from django.utils import timezone


class UserManager(BaseUserManager):
    """Creates users identified by email instead of username."""

    def _create_user(self, email, password, **extra_fields):
        if not email:
            raise ValueError("An email address is required.")
        email = self.normalize_email(email).lower()
        user = self.model(email=email, **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_user(self, email, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", False)
        extra_fields.setdefault("is_superuser", False)
        return self._create_user(email, password, **extra_fields)

    def create_superuser(self, email, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        if extra_fields.get("is_staff") is not True:
            raise ValueError("Superuser must have is_staff=True.")
        if extra_fields.get("is_superuser") is not True:
            raise ValueError("Superuser must have is_superuser=True.")
        return self._create_user(email, password, **extra_fields)


class User(AbstractUser):
    username = None
    email = models.EmailField("email address", unique=True)
    email_verified_at = models.DateTimeField(null=True, blank=True)
    phone_number = models.CharField(max_length=20, blank=True)
    country = models.CharField(max_length=2, blank=True)

    # Income details from the setup ("Salary Income Source"): used for the next split date and reminders (FR-08)
    employer = models.CharField(max_length=100, blank=True)
    expected_salary_kobo = models.BigIntegerField(null=True, blank=True)
    payday_day = models.PositiveSmallIntegerField(null=True, blank=True)  # day of the month, 1 to 31
    # Set when the user finishes (or skips) "Configure your Salary Partitions" on the dashboard
    setup_completed_at = models.DateTimeField(null=True, blank=True)

    # Profile & Settings (PRD FR-24, FR-25)
    password_changed_at = models.DateTimeField(null=True, blank=True)  # stamped by set_password below
    closed_at = models.DateTimeField(null=True, blank=True)  # account closed by the user; records are kept
    # Profile photo, stored on Cloudinary (Render's disk is wiped on every deploy). Only its id and version
    # are kept here; profiles/photos.py builds the picture's address from them.
    photo_public_id = models.CharField(max_length=200, blank=True)
    photo_version = models.PositiveBigIntegerField(null=True, blank=True)
    # Optional emails the user can switch off (FR-24). Mandatory notices are always sent.
    email_salary_received = models.BooleanField(default=True)
    email_receipts = models.BooleanField(default=True)
    email_reminders = models.BooleanField(default=True)
    email_monthly_summary = models.BooleanField(default=True)

    # Identity verification (KYC) status, using the PRD's statuses (FR-05).
    # Money can only move once this is "approved" (FR-06); the KYC flow itself comes with the KYC feature.
    KYC_NOT_STARTED = "not_started"
    KYC_APPROVED = "approved"
    KYC_STATUS_CHOICES = [
        (KYC_NOT_STARTED, "Not started"),
        ("in_progress", "In progress"),
        ("pending_review", "Pending review"),
        ("action_required", "Action required"),
        (KYC_APPROVED, "Approved"),
        ("rejected", "Rejected"),
        ("reverification_required", "Re-verification required"),
    ]
    kyc_status = models.CharField(max_length=30, choices=KYC_STATUS_CHOICES, default=KYC_NOT_STARTED)

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = ["first_name", "last_name"]

    objects = UserManager()

    def set_password(self, raw_password):
        """Every password change (sign-up, reset, Settings) records when it happened, shown in Settings."""
        super().set_password(raw_password)
        self.password_changed_at = timezone.now()

    @property
    def is_kyc_approved(self):
        return self.kyc_status == self.KYC_APPROVED

    @property
    def is_email_verified(self):
        return self.email_verified_at is not None

    def __str__(self):
        return self.email


class EmailVerificationCode(models.Model):
    """A 6-digit email code. Only its hash is stored; it expires, is single use and allows limited attempts."""

    LIFETIME = timedelta(minutes=15)
    MAX_ATTEMPTS = 5

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="verification_codes",
    )
    code_hash = models.CharField(max_length=128)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    attempts = models.PositiveSmallIntegerField(default=0)
    used_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    @property
    def is_usable(self):
        return (
            self.used_at is None
            and self.attempts < self.MAX_ATTEMPTS
            and timezone.now() < self.expires_at
        )

    def __str__(self):
        return f"Code for {self.user} at {self.created_at:%Y-%m-%d %H:%M}"