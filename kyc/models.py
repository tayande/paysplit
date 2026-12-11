"""
One KycVerification per attempt: which ID was used (masked), what the provider said, and when.
This is the audit record for verification (scope §6). The full BVN/NIN and the selfie are never stored:
the number lives only in the user's session until the selfie step finishes.
"""
from django.conf import settings
from django.db import models


class KycVerification(models.Model):
    ID_TYPE_CHOICES = [("bvn", "BVN"), ("nin", "NIN")]

    # Statuses follow the PRD (FR-05); the user's overall kyc_status mirrors the latest attempt
    IN_PROGRESS = "in_progress"
    ACTION_REQUIRED = "action_required"
    APPROVED = "approved"
    REJECTED = "rejected"
    STATUS_CHOICES = [
        (IN_PROGRESS, "In progress"),
        (ACTION_REQUIRED, "Action required"),
        (APPROVED, "Approved"),
        (REJECTED, "Rejected"),
    ]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="kyc_verifications")
    provider = models.CharField(max_length=30)
    id_type = models.CharField(max_length=3, choices=ID_TYPE_CHOICES)
    id_number_masked = models.CharField(max_length=11)  # e.g. *******2222
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=IN_PROGRESS)
    liveness_score = models.FloatField(null=True, blank=True)
    match_confidence = models.FloatField(null=True, blank=True)
    selfie_attempts = models.PositiveSmallIntegerField(default=0)
    failure_reason = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.user} {self.get_id_type_display()} {self.id_number_masked} ({self.status})"
