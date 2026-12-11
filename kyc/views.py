import base64
import binascii

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.shortcuts import redirect, render

from accounts.views import onboarding_steps
from payments import get_provider as get_payment_provider
from payments.models import SalaryAccount
from payments.services import open_salary_account

from . import services
from .forms import IdentityForm
from .models import KycVerification
from .provider import IdentityNotFound, VerificationError
from .router import provider_for

# The ID number is kept only in the session, between the identity and selfie steps
SESSION_NUMBER = "kyc_id_number"
SESSION_VERIFICATION = "kyc_verification_id"

IDENTITY_CHECKS_PER_HOUR = 5
MAX_SELFIE_BYTES = 2 * 1024 * 1024  # matches the 2MB limit shown in the design


def _over_limit(user, action, limit):
    """Counts an action per user per hour; True once the limit is reached."""
    key = f"kyc:{action}:{user.pk}"
    count = cache.get_or_set(key, 0, 60 * 60)
    if count >= limit:
        return True
    cache.incr(key)
    return False


def _clear_session(request):
    request.session.pop(SESSION_NUMBER, None)
    request.session.pop(SESSION_VERIFICATION, None)


@login_required
def identity_view(request):
    """Step 2 of Complete KYC: Select Verification Region and enter a BVN or NIN (PRD FR-04)."""
    if request.user.is_kyc_approved:
        return redirect("kyc:liveness")

    form = IdentityForm(request.POST or None, initial={"region": "ng" if request.user.country in ("", "NG") else "intl"})
    if request.method == "POST" and form.is_valid():
        provider = provider_for(request.user.country)
        data = form.cleaned_data
        label = data["id_type"].upper()
        if provider is None:
            form.add_error(None, "International ID verification is not available yet for your country.")
        elif _over_limit(request.user, "identity", IDENTITY_CHECKS_PER_HOUR):
            form.add_error(None, "Too many attempts. Please try again in an hour.")
        else:
            try:
                verification = services.start_identity_check(request.user, provider, data["id_type"], data["number"])
            except IdentityNotFound:
                form.add_error("number", f"We could not find this {label}. Check the number and try again.")
            except VerificationError:
                form.add_error(None, "Verification is temporarily unavailable. Please try again in a moment.")
            else:
                request.session[SESSION_NUMBER] = data["number"]
                request.session[SESSION_VERIFICATION] = verification.pk
                messages.success(request, f"{label} confirmed. One last step: a quick selfie.")
                return redirect("kyc:liveness")

    return render(request, "kyc/identity.html", {"form": form, "steps": onboarding_steps(request.user, "identity")})


def _image_from_data_url(data_url):
    """The camera snapshot arrives as 'data:image/jpeg;base64,...'; Dojah wants only the Base64 part."""
    prefix = "data:image/jpeg;base64,"
    if not data_url.startswith(prefix):
        return None
    encoded = data_url[len(prefix):]
    try:
        raw = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError):
        return None
    if not raw or len(raw) > MAX_SELFIE_BYTES:
        return None
    return encoded


@login_required
def liveness_view(request):
    """Step 3 of Complete KYC: Biometric Liveness. Approval needs a live person AND a face match."""
    context = {"steps": onboarding_steps(request.user, "liveness")}
    if request.user.is_kyc_approved:
        context.update({"approved": True, "steps": onboarding_steps(request.user, "done")})
        latest = services.latest_verification(request.user)
        context["id_label"] = latest.get_id_type_display() if latest else "ID"
        context["salary_account"] = SalaryAccount.objects.filter(user=request.user).first()
        return render(request, "kyc/liveness.html", context)

    number = request.session.get(SESSION_NUMBER)
    verification = KycVerification.objects.filter(
        pk=request.session.get(SESSION_VERIFICATION),
        user=request.user,
        status__in=[KycVerification.IN_PROGRESS, KycVerification.ACTION_REQUIRED],
    ).first()
    if not number or verification is None:
        _clear_session(request)
        return redirect("kyc:identity")

    if request.method == "POST":
        image = _image_from_data_url(request.POST.get("selfie", ""))
        if image is None:
            context["error"] = "We did not receive a clear photo. Please take the shot again."
        else:
            try:
                services.submit_selfie(verification, provider_for(request.user.country), number, image)
            except VerificationError:
                context["error"] = "Verification is temporarily unavailable. Please try again in a moment."
            else:
                if verification.status == KycVerification.APPROVED:
                    # Open the salary account now, while the BVN/NIN is still in the session (PRD FR-07);
                    # the number is then dropped and never stored
                    open_salary_account(request.user, get_payment_provider(), verification.id_type, number)
                    _clear_session(request)
                    return redirect("kyc:liveness")
                if verification.status == KycVerification.REJECTED:
                    _clear_session(request)
                    messages.error(request, f"{verification.failure_reason} Please start again with your BVN or NIN.")
                    return redirect("kyc:identity")
                remaining = services.MAX_SELFIE_ATTEMPTS - verification.selfie_attempts
                context["error"] = f"{verification.failure_reason} Please try again ({remaining} attempts left)."

    context["id_label"] = verification.get_id_type_display()
    return render(request, "kyc/liveness.html", context)
