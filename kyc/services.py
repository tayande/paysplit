"""
KYC steps. Each step updates the attempt record and the user's overall kyc_status together,
so the status shown everywhere always matches the latest provider result (PRD FR-05).
"""
from django.db import transaction

from audit.models import AuditLog
from audit.services import record
from notifications import services as notifications

from .models import KycVerification
from .provider import IdentityNotFound

MAX_SELFIE_ATTEMPTS = 5


def mask(number):
    return "*" * (len(number) - 4) + number[-4:]


def _set_status(verification, status, reason=""):
    with transaction.atomic():
        verification.status = status
        verification.failure_reason = reason
        verification.save()
        verification.user.kyc_status = status
        verification.user.save(update_fields=["kyc_status"])
        details = f"{verification.get_id_type_display()} {verification.id_number_masked}: {verification.get_status_display()}"
        record(AuditLog.VERIFICATION, actor=verification.user, target_user=verification.user,
               details=f"{details}. {reason}" if reason else details)
        notifications.verification_result(verification)


def start_identity_check(user, provider, id_type, number):
    """
    Step 2: confirm the BVN or NIN exists. Returns the attempt record.
    Raises IdentityNotFound (nothing saved) or VerificationError (provider trouble).
    """
    provider.check_identity(id_type, number)
    verification = KycVerification.objects.create(
        user=user, provider=provider.name, id_type=id_type, id_number_masked=mask(number)
    )
    _set_status(verification, KycVerification.IN_PROGRESS)
    return verification


def submit_selfie(verification, provider, number, image_base64):
    """
    Step 3: liveness plus face match. Approved only when both pass (PRD FR-04).
    A failed selfie can be retried a few times; after that the attempt is rejected and
    the user starts again from the identity step.
    """
    verification.selfie_attempts += 1
    try:
        result = provider.check_selfie(verification.id_type, number, image_base64)
    except IdentityNotFound:
        _set_status(verification, KycVerification.REJECTED, "The provider has no record for this ID.")
        return verification

    verification.liveness_score = result.liveness_score
    verification.match_confidence = result.match_confidence
    if result.is_live and result.face_matches:
        _set_status(verification, KycVerification.APPROVED)
    elif verification.selfie_attempts >= MAX_SELFIE_ATTEMPTS:
        _set_status(verification, KycVerification.REJECTED, "Too many unsuccessful selfie attempts.")
    else:
        reason = "We could not confirm a live person." if not result.is_live else "Your face did not match the ID photo."
        _set_status(verification, KycVerification.ACTION_REQUIRED, reason)
    return verification


def latest_verification(user):
    return KycVerification.objects.filter(user=user).first()

