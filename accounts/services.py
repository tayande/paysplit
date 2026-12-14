"""Business logic for email verification and login protection, kept out of the views so it can be tested directly."""
import logging
import secrets
from datetime import timedelta

from django.contrib.auth.hashers import check_password, make_password
from django.core.cache import cache
from django.core.mail import send_mail
from django.db import transaction
from django.utils import timezone

from .models import EmailVerificationCode

RESEND_COOLDOWN_SECONDS = 60
MAX_CODES_PER_HOUR = 5
LOGIN_MAX_FAILURES = 5
LOGIN_LOCK_SECONDS = 15 * 60
logger = logging.getLogger(__name__)


# ---------- Email verification ----------

def _generate_code():
    """A cryptographically random 6-digit code, e.g. '048213'."""
    return f"{secrets.randbelow(1_000_000):06d}"


def can_send_code(user):
    """Return (allowed, seconds_to_wait): one code per minute, five per hour."""
    now = timezone.now()
    recent = list(
        EmailVerificationCode.objects.filter(user=user, created_at__gte=now - timedelta(hours=1))
        .order_by("created_at")
        .values_list("created_at", flat=True)
    )
    if len(recent) >= MAX_CODES_PER_HOUR:
        wait = recent[0] + timedelta(hours=1) - now
        return False, max(int(wait.total_seconds()), 1)
    if recent:
        since_last = (now - recent[-1]).total_seconds()
        if since_last < RESEND_COOLDOWN_SECONDS:
            return False, int(RESEND_COOLDOWN_SECONDS - since_last) + 1
    return True, 0


def send_verification_code(user):
    """Retire earlier codes, save a new one, and return whether its email was sent."""
    code = _generate_code()
    now = timezone.now()
    with transaction.atomic():
        EmailVerificationCode.objects.filter(user=user, used_at__isnull=True).update(used_at=now)
        EmailVerificationCode.objects.create(
            user=user,
            code_hash=make_password(code),
            expires_at=now + EmailVerificationCode.LIFETIME,
        )
    try:
        sent = send_mail(
            subject="Your PaySplit verification code",
            message=(
                f"Hi {user.first_name},\n\n"
                f"Your PaySplit verification code is {code}.\n"
                "It expires in 15 minutes and can be used once.\n\n"
                "If you did not create a PaySplit account, you can ignore this email."
            ),
            from_email=None,
            recipient_list=[user.email],
        )
    except Exception:
        logger.exception("Verification code email delivery failed")
        return False
    if not sent:
        logger.warning("Verification code email was not accepted for delivery")
        return False
    return True


def verify_code(user, code):
    """Return (ok, error_message). The row is locked so two requests cannot both spend one code."""
    now = timezone.now()
    with transaction.atomic():
        record = (
            EmailVerificationCode.objects.select_for_update()
            .filter(user=user, used_at__isnull=True)
            .first()
        )
        if record is None or now >= record.expires_at:
            return False, "This code has expired. Request a new one."
        if record.attempts >= EmailVerificationCode.MAX_ATTEMPTS:
            return False, "Too many wrong attempts. Request a new code."
        if not check_password(code, record.code_hash):
            record.attempts += 1
            record.save(update_fields=["attempts"])
            left = EmailVerificationCode.MAX_ATTEMPTS - record.attempts
            if left == 0:
                return False, "Too many wrong attempts. Request a new code."
            return False, f"That code is not right. {left} attempts left."
        record.used_at = now
        record.save(update_fields=["used_at"])
        user.email_verified_at = now
        user.save(update_fields=["email_verified_at"])
    return True, ""


# ---------- Login rate limiting ----------

def _login_key(email):
    return f"login-failures:{email.lower()}"


def login_locked(email):
    return cache.get(_login_key(email), 0) >= LOGIN_MAX_FAILURES


def record_login_failure(email):
    key = _login_key(email)
    cache.add(key, 0, LOGIN_LOCK_SECONDS)
    try:
        cache.incr(key)
    except ValueError:
        cache.set(key, 1, LOGIN_LOCK_SECONDS)


def clear_login_failures(email):
    cache.delete(_login_key(email))
