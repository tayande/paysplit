"""
Profile & Settings (Figma "Profile & Setting"; PRD FR-24 and FR-25). One page with several sections;
each form posts a hidden "section" so only that section is checked and saved.
"""
from django.contrib import messages
from django.contrib.auth import update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import PasswordChangeForm
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.forms import DIAL_CODES, SUPPORTED_COUNTRIES
from audit.models import AuditLog
from audit.services import record
from notifications import services as notifications
from dashboard.forms import IncomeForm
from payments.models import SalaryAccount

from . import photos, services
from .export import build_export
from .forms import CloseAccountForm, PersonalForm, PreferencesForm

PREFERENCE_FIELDS = list(PreferencesForm.base_fields)


def _national(user):
    """The saved phone number without its dialling code, for the phone box (e.g. +2348034567890 -> 8034567890)."""
    dial = DIAL_CODES.get(user.country, "")
    number = user.phone_number or ""
    return number[len(dial):] if dial and number.startswith(dial) else number


@login_required
def profile_view(request):
    user = request.user
    section = request.POST.get("section") if request.method == "POST" else None
    posted = lambda name: request.POST if section == name else None  # noqa: E731 (only the section sent is bound)

    personal = PersonalForm(posted("personal"), lock_names=user.is_kyc_approved, initial={
        "first_name": user.first_name, "last_name": user.last_name,
        "country": user.country or "NG", "phone_number": _national(user),
    })
    income = IncomeForm(posted("income"), user=user)
    preferences = PreferencesForm(posted("preferences"), initial={f: getattr(user, f) for f in PREFERENCE_FIELDS})
    password = PasswordChangeForm(user, posted("password"))
    password.fields["old_password"].widget.attrs.pop("autofocus", None)  # don't jump down the page on load
    close = CloseAccountForm(posted("close"), user=user)

    if section == "photo" and photos.enabled():
        upload = request.FILES.get("photo")
        try:
            if not upload:
                raise photos.PhotoError("Choose a photo first.")
            photos.upload_photo(user, upload)
        except photos.PhotoError as error:
            messages.error(request, str(error))
        else:
            record(AuditLog.PROFILE_UPDATED, request=request, details="Profile photo changed")
            messages.success(request, "Your profile photo was updated.")
        return redirect("profiles:profile")

    if section == "photo_remove" and user.photo_public_id:
        photos.remove_photo(user)
        record(AuditLog.PROFILE_UPDATED, request=request, details="Profile photo removed")
        messages.success(request, "Your profile photo was removed.")
        return redirect("profiles:profile")

    if section == "personal" and personal.is_valid():
        data = personal.cleaned_data
        user.first_name, user.last_name = data["first_name"].strip(), data["last_name"].strip()
        user.country, user.phone_number = data["country"], data["phone_number"]
        user.save(update_fields=["first_name", "last_name", "country", "phone_number"])
        record(AuditLog.PROFILE_UPDATED, request=request, details="Name, country and phone number")
        messages.success(request, "Your personal details were saved.")
        return redirect("profiles:profile")

    if section == "income" and income.is_valid():
        data = income.cleaned_data
        user.employer, user.expected_salary_kobo, user.payday_day = data["employer"], data["salary"], data["payday_day"]
        user.save(update_fields=["employer", "expected_salary_kobo", "payday_day"])
        record(AuditLog.SALARY_SOURCE_UPDATED, request=request,
               details=f"{data['employer']}, payday day {data['payday_day']}")
        messages.success(request, "Your salary income source was saved. Reminders and your next split date now use it.")
        return redirect("profiles:profile")

    if section == "preferences" and preferences.is_valid():
        for field in PREFERENCE_FIELDS:
            setattr(user, field, preferences.cleaned_data[field])
        user.save(update_fields=PREFERENCE_FIELDS)
        switched_off = [preferences.fields[f].label for f in PREFERENCE_FIELDS if not preferences.cleaned_data[f]]
        record(AuditLog.PREFERENCES_UPDATED, request=request,
               details="Emails off: " + (", ".join(switched_off) if switched_off else "none"))
        messages.success(request, "Your notification preferences were saved.")
        return redirect("profiles:profile")

    if section == "password" and password.is_valid():
        password.save()  # set_password also records when it changed
        update_session_auth_hash(request, password.user)  # stay signed in after the change
        record(AuditLog.PASSWORD_CHANGED, request=request)
        notifications.password_changed(user)
        messages.success(request, "Your password was changed.")
        return redirect("profiles:profile")

    account = SalaryAccount.objects.filter(user=user).first()
    return render(request, "profiles/profile.html", {
        "personal": personal, "income": income, "preferences": preferences, "password_form": password,
        "close_form": close, "close_block": services.close_block_reason(user),
        "open_section": section,
        "photos_enabled": photos.enabled(),
        "account": account,
        "account_id": services.account_id(user),
        "next_step": services.verification_next_step(user),
        "wallets": services.wallet_rows(user),
        "countries": SUPPORTED_COUNTRIES,
        "dial_code": DIAL_CODES.get(personal["country"].value() or "NG", "+234"),
    }, status=400 if section else 200)


@login_required
def export_view(request):
    """
    Download my data (scope §6 "Data & privacy"): the signed-in user's own data as a JSON file.
    Only ever the requester's data; each download is written to the audit log.
    """
    data = build_export(request.user)
    record(AuditLog.DATA_EXPORTED, request=request)
    response = JsonResponse(data, json_dumps_params={"indent": 2, "ensure_ascii": False})
    filename = f"paysplit-my-data-{timezone.localdate():%Y-%m-%d}.json"
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    response["Cache-Control"] = "no-store"  # personal data: never kept in a shared cache
    return response


@login_required
@require_POST
def close_account_view(request):
    """Close the account after the password is confirmed and nothing is left in it (PRD FR-25)."""
    form = CloseAccountForm(request.POST, user=request.user)
    reason = services.close_block_reason(request.user)
    if reason:
        messages.error(request, f"Your account cannot be closed yet. {reason}")
        return redirect("profiles:profile")
    if not form.is_valid():
        messages.error(request, "Your account was not closed: " + " ".join(form.errors.get("password", [])))
        return redirect("profiles:profile")
    services.close_account(request)
    messages.success(request, "Your account is closed. Your transaction records are kept.")
    return redirect("accounts:login")
