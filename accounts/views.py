import phonenumbers
from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from audit.models import AuditLog
from audit.services import record
from config.ratelimit import limit_posts
from notifications import services as notifications

from . import services
from .forms import DIAL_CODES, SUPPORTED_COUNTRIES, LoginForm, ProfileBasicsForm, SignUpForm
from .models import User

PENDING_KEY = "pending_verification_user_id"
REMEMBER_ME_SECONDS = 30 * 24 * 60 * 60


def _pending_user(request):
    """The user who signed up (or tried to log in) but has not verified their email yet."""
    user_id = request.session.get(PENDING_KEY)
    if not user_id:
        return None
    return User.objects.filter(pk=user_id, email_verified_at__isnull=True).first()


def _wait_text(seconds):
    if seconds >= 60:
        minutes = (seconds + 59) // 60
        return f"{minutes} minute{'s' if minutes != 1 else ''}"
    return f"{seconds} seconds"


@limit_posts("signup", limit=5, window_seconds=60 * 60,
             message="Too many sign-ups from this connection. Please wait an hour and try again.")
def signup_view(request):
    if request.user.is_authenticated:
        return redirect("dashboard:home")
    form = SignUpForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        request.session[PENDING_KEY] = user.pk
        if not services.send_verification_code(user):
            messages.error(request, "We couldn't send your code just now. Please use Resend code below to try again.")
        return redirect("accounts:verify_email")
    return render(request, "accounts/signup.html", {"form": form})


def verify_email_view(request):
    if request.user.is_authenticated:
        return redirect("dashboard:home")
    user = _pending_user(request)
    if user is None:
        messages.info(request, "Sign in to verify your email.")
        return redirect("accounts:login")

    error = ""
    if request.method == "POST":
        code = "".join(digit.strip() for digit in request.POST.getlist("digit"))
        if len(code) != 6 or not code.isdigit():
            error = "Enter the 6-digit code from your email."
        else:
            ok, error = services.verify_code(user, code)
            if ok:
                request.session.pop(PENDING_KEY, None)
                login(request, user)
                notifications.welcome(user)  # welcome email (scope §6), sent once
                return redirect("accounts:welcome")
    return render(request, "accounts/verify_email.html", {"email": user.email, "error": error})


@require_POST
def resend_code_view(request):
    user = _pending_user(request)
    if user is None:
        return redirect("accounts:login")
    allowed, wait = services.can_send_code(user)
    if allowed:
        if services.send_verification_code(user):
            messages.success(request, "We sent you a new code.")
        else:
            messages.error(request, "We couldn't send your code just now. Please try again shortly.")
    else:
        messages.error(request, f"Please wait {_wait_text(wait)} before requesting another code.")
    return redirect("accounts:verify_email")


def login_view(request):
    if request.user.is_authenticated:
        return redirect("dashboard:home")
    form = LoginForm(request.POST or None)
    error = ""
    if request.method == "POST" and form.is_valid():
        email = form.cleaned_data["email"].strip().lower()
        if services.login_locked(email):
            error = "Too many failed attempts. Try again in 15 minutes or reset your password."
        else:
            user = authenticate(request, email=email, password=form.cleaned_data["password"])
            if user is None:
                services.record_login_failure(email)
                record(AuditLog.LOGIN_FAILED, details=email, request=request)
                error = "Incorrect email or password."
            elif user.is_staff:
                # Staff use the separate admin sign-in (PRD FR-29)
                error = "This is a staff account. Please sign in on the staff sign-in page."
            else:
                services.clear_login_failures(email)
                if not user.is_email_verified:
                    request.session[PENDING_KEY] = user.pk
                    allowed, _ = services.can_send_code(user)
                    if allowed and not services.send_verification_code(user):
                        messages.error(request, "We couldn't send your code just now. Please use Resend code below to try again.")
                    else:
                        messages.info(request, "Please verify your email to continue.")
                    return redirect("accounts:verify_email")
                login(request, user)
                record(AuditLog.LOGIN, request=request)
                notifications.new_sign_in(request, user)  # security alert (scope §6)
                # Ticked: 30-day session. Unticked: session ends when the browser closes.
                request.session.set_expiry(REMEMBER_ME_SECONDS if form.cleaned_data["remember"] else 0)
                return redirect("dashboard:home")
    return render(request, "accounts/login.html", {"form": form, "error": error})


@require_POST
def logout_view(request):
    logout(request)
    return redirect("landing")


@login_required
def welcome_view(request):
    return render(request, "accounts/welcome.html")

# ---------- Onboarding: Complete KYC ----------

def _national_number(user):
    """The saved number without its country code, for the phone box, e.g. 803 456 7890."""
    if not user.phone_number:
        return ""
    number = phonenumbers.parse(user.phone_number, None)
    return phonenumbers.format_number(number, phonenumbers.PhoneNumberFormat.NATIONAL).lstrip("0")


def onboarding_steps(user, current):
    """The Complete KYC step list on the left: each step is done, current or still to do."""
    profile_done = bool(user.country and user.phone_number)
    # The ID number is accepted before the selfie step, so identity is done once the status moves on
    identity_done = user.kyc_status in ("in_progress", "action_required", "approved")
    steps = [
        ("profile", "Profile Basics", profile_done),
        ("identity", "Identity Verification", identity_done),
        ("liveness", "Biometrics Liveness", user.is_kyc_approved),
    ]
    return [
        {"label": label, "state": "current" if key == current else ("done" if done else "todo")}
        for key, label, done in steps
    ]


@login_required
def onboarding_profile_view(request):
    """
    Step 1 of Complete KYC (Figma "KYC"): Profile Basics, country and phone number (PRD FR-03).
    Skip step leaves it for later; the onboarding prompt brings the user back (FR-02).
    """
    user = request.user
    initial = {"country": user.country or "NG", "phone_number": _national_number(user)}
    form = ProfileBasicsForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        user.country = form.cleaned_data["country"]
        user.phone_number = form.cleaned_data["phone_number"]
        user.save(update_fields=["country", "phone_number"])
        messages.success(request, "Profile saved.")
        return redirect("kyc:identity")

    selected = form["country"].value() or "NG"
    return render(
        request,
        "accounts/onboarding_profile.html",
        {
            "form": form,
            "countries": SUPPORTED_COUNTRIES,
            "dial_code": DIAL_CODES.get(selected, "+234"),
            "steps": onboarding_steps(user, "profile"),
        },
    )
