"""
The audit log: every staff action is written here (PRD: sensitive actions are auditable; FR-33).
Rows are only ever added, never changed or deleted.
"""
from django.conf import settings
from django.db import models


class AuditLog(models.Model):
    LOGIN = "login"
    LOGIN_REFUSED = "login_refused"
    VIEW_USER = "view_user"
    PAY_SALARY = "pay_salary"
    PAY_SALARY_REFUSED = "pay_salary_refused"
    UPDATE_PROFILE = "update_profile"
    CHANGE_PASSWORD = "change_password"
    ACTION_CHOICES = [
        (LOGIN, "Signed in"),
        (LOGIN_REFUSED, "Sign-in refused"),
        (VIEW_USER, "Viewed a user"),
        (PAY_SALARY, "Paid a salary (sandbox)"),
        (PAY_SALARY_REFUSED, "Pay salary refused"),
        (UPDATE_PROFILE, "Updated own profile"),
        (CHANGE_PASSWORD, "Changed own password"),
    ]

    # Who did it (empty for a refused sign-in by an unknown or non-staff email)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    action = models.CharField(max_length=30, choices=ACTION_CHOICES)
    # Which user it was about, if any
    target_user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    details = models.CharField(max_length=300, blank=True)  # e.g. "₦250,000.00, ledger SAL-SIM-…"
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"{self.created_at:%Y-%m-%d %H:%M} {self.actor} {self.action}"
