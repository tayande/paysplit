"""
Notifications: messages shown in the app (the bell) and, for important events, also sent by email.
"""
from django.conf import settings
from django.db import models


class Notification(models.Model):
    SALARY_RECEIVED = "salary_received"
    SPLIT_COMPLETED = "split_completed"
    SPLIT_PROBLEM = "split_problem"
    PAYOUT_FAILED = "payout_failed"
    UPCOMING_SPLIT = "upcoming_split"
    MONTHLY_SUMMARY = "monthly_summary"
    VERIFICATION_RESULT = "verification_result"
    DISBURSEMENT_RECEIPT = "disbursement_receipt"
    SECURITY_ALERT = "security_alert"
    WELCOME = "welcome"
    KIND_CHOICES = [
        (SALARY_RECEIVED, "Salary received"),
        (SPLIT_COMPLETED, "Split completed"),
        (SPLIT_PROBLEM, "Split needs attention"),
        (PAYOUT_FAILED, "Payout failed"),
        (UPCOMING_SPLIT, "Upcoming split"),
        (MONTHLY_SUMMARY, "Monthly summary"),
        (VERIFICATION_RESULT, "Verification result"),
        (DISBURSEMENT_RECEIPT, "Disbursement receipt"),
        (SECURITY_ALERT, "Security alert"),
        (WELCOME, "Welcome"),
    ]

    # Emails the user may switch off in Settings (PRD FR-24), by kind -> the User field that holds the choice.
    # Every other kind is a mandatory service notice (failed payouts, splits needing attention, verification).
    OPTIONAL_EMAILS = {
        SALARY_RECEIVED: "email_salary_received",
        SPLIT_COMPLETED: "email_receipts",
        DISBURSEMENT_RECEIPT: "email_receipts",
        UPCOMING_SPLIT: "email_reminders",
        MONTHLY_SUMMARY: "email_monthly_summary",
    }

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notifications")
    kind = models.CharField(max_length=30, choices=KIND_CHOICES)
    title = models.CharField(max_length=120)
    body = models.CharField(max_length=500)
    link = models.CharField(max_length=200, blank=True)  # a page in the app, e.g. /split-rules/history/3/
    # For scheduled messages: e.g. "summary:2026-11", so a job that runs twice cannot send it twice
    key = models.CharField(max_length=60, null=True, blank=True)
    read_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [models.UniqueConstraint(fields=["user", "key"], name="one_notification_per_key")]

    def __str__(self):
        return f"{self.user}: {self.title}"
