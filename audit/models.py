"""
The audit log: who did what and when, for sensitive actions (scope §6 "Audit log": rule changes,
disbursements, verification and logins; PRD FR-25 and FR-33: profile and settings changes; PRD 10.6: admin actions).
Rows are only ever added, never changed or deleted.
"""
from django.conf import settings
from django.db import models


class AuditLog(models.Model):
    # Customers
    LOGIN = "login"
    LOGIN_FAILED = "login_failed"
    RULE_CREATED = "rule_created"
    RULE_UPDATED = "rule_updated"
    RULE_PAUSED = "rule_paused"
    RULE_ACTIVATED = "rule_activated"
    RULE_DELETED = "rule_deleted"
    VERIFICATION = "verification"
    PROFILE_UPDATED = "profile_updated"
    SALARY_SOURCE_UPDATED = "salary_source_updated"
    PREFERENCES_UPDATED = "preferences_updated"
    PASSWORD_CHANGED = "password_changed"
    ACCOUNT_CLOSED = "account_closed"
    DATA_EXPORTED = "data_exported"
    # Disbursements (done by the system, so they have no actor)
    SPLIT_FINISHED = "split_finished"
    PAYOUT_PAID = "payout_paid"
    PAYOUT_FAILED = "payout_failed"
    # Staff
    STAFF_LOGIN = "staff_login"
    STAFF_LOGIN_REFUSED = "staff_login_refused"
    VIEW_USER = "view_user"
    PAY_SALARY = "pay_salary"
    PAY_SALARY_REFUSED = "pay_salary_refused"
    UPDATE_PROFILE = "update_profile"
    CHANGE_PASSWORD = "change_password"
    ALERT_RESOLVED = "alert_resolved"

    ACTION_CHOICES = [
        (LOGIN, "Signed in"),
        (LOGIN_FAILED, "Sign-in failed"),
        (RULE_CREATED, "Created a split rule"),
        (RULE_UPDATED, "Edited a split rule"),
        (RULE_PAUSED, "Paused a split rule"),
        (RULE_ACTIVATED, "Activated a split rule"),
        (RULE_DELETED, "Deleted a split rule"),
        (VERIFICATION, "Identity verification result"),
        (PROFILE_UPDATED, "Updated personal details"),
        (SALARY_SOURCE_UPDATED, "Updated salary income source"),
        (PREFERENCES_UPDATED, "Changed notification preferences"),
        (PASSWORD_CHANGED, "Changed password"),
        (ACCOUNT_CLOSED, "Closed account"),
        (DATA_EXPORTED, "Downloaded their data"),
        (SPLIT_FINISHED, "Salary split finished"),
        (PAYOUT_PAID, "Payout paid"),
        (PAYOUT_FAILED, "Payout failed"),
        (STAFF_LOGIN, "Staff signed in"),
        (STAFF_LOGIN_REFUSED, "Staff sign-in refused"),
        (VIEW_USER, "Staff viewed a user"),
        (PAY_SALARY, "Staff paid a salary (sandbox)"),
        (PAY_SALARY_REFUSED, "Staff pay salary refused"),
        (UPDATE_PROFILE, "Staff updated own profile"),
        (CHANGE_PASSWORD, "Staff changed own password"),
        (ALERT_RESOLVED, "Staff closed a reconciliation alert"),
    ]

    # Who did it. Empty when the system did it (a split or payout) or nobody was signed in (a failed sign-in).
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
        return f"{self.created_at:%Y-%m-%d %H:%M} {self.actor or 'System'} {self.action}"
