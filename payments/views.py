import logging
import re

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from kyc.services import latest_verification
from ledger.services import balance_of, get_salary_account

from . import get_provider, services
from .models import SalaryAccount, WebhookEvent
from .provider import InvalidWebhook, ProviderError

logger = logging.getLogger(__name__)

SYNCS_PER_MINUTE = 6


@login_required
def salary_account_view(request):
    """
    The user's dedicated salary account (PRD FR-07): bank details to give an employer, status,
    balance from the ledger, and the salary payments received.
    """
    account = SalaryAccount.objects.filter(user=request.user).first()
    context = {
        "account": account,
        "balance": balance_of(get_salary_account(request.user)),
        "received": services.salary_received_kobo(request.user),
        "credits": account.credits.all()[:20] if account else [],
        "verification": latest_verification(request.user),
    }
    return render(request, "payments/salary_account.html", context)


@login_required
@require_POST
def sync_view(request):
    """"Check for new payments": ask the provider for this account's payments and record any new ones."""
    account = SalaryAccount.objects.filter(user=request.user, status=SalaryAccount.ACTIVE).first()
    if account is None:
        return redirect("payments:salary_account")
    key = f"salary-sync:{request.user.pk}"
    if cache.get_or_set(key, 0, 60) >= SYNCS_PER_MINUTE:
        messages.error(request, "Please wait a minute before checking again.")
        return redirect("payments:salary_account")
    cache.incr(key)
    try:
        new = services.sync_salary_credits(account, get_provider())
    except ProviderError:
        messages.error(request, "Payments could not be checked right now. Please try again in a moment.")
    else:
        messages.success(request, f"{new} new payment{'s' if new != 1 else ''} recorded." if new else "No new payments yet.")
    return redirect("payments:salary_account")


@login_required
@require_POST
def retry_view(request):
    """
    If opening the account failed, the user enters the same BVN/NIN again (it was not kept).
    It must end with the same 4 digits as the approved verification.
    """
    verification = latest_verification(request.user)
    number = request.POST.get("number", "").strip()
    if not request.user.is_kyc_approved or verification is None:
        return redirect("kyc:identity")
    if not re.fullmatch(r"\d{11}", number) or not verification.id_number_masked.endswith(number[-4:]):
        messages.error(request, f"Enter the same {verification.get_id_type_display()} you verified with.")
        return redirect("payments:salary_account")
    account = services.open_salary_account(request.user, get_provider(), verification.id_type, number)
    if account.status == SalaryAccount.ACTIVE:
        messages.success(request, "Your salary account is ready.")
    else:
        messages.error(request, "The salary account could not be created yet. Please try again shortly.")
    return redirect("payments:salary_account")


@csrf_exempt
@require_POST
def hepaid_webhook_view(request):
    """
    HePaid tells us something happened. The signature is checked first; each event id is handled once.
    For a salary credit we do not trust the webhook's amount: we sync the account from HePaid's API,
    which records the payment exactly once (scope §5: idempotency, webhooks, reconciliation).
    For a payout (transfer.*) we likewise ask HePaid for the transfer's status before recording it.
    """
    provider = get_provider()
    try:
        event = provider.parse_webhook(request.headers, request.body)
    except InvalidWebhook as error:
        logger.warning("Rejected HePaid webhook: %s", error)
        return JsonResponse({"ok": False}, status=400)

    try:
        with transaction.atomic():
            WebhookEvent.objects.create(provider=provider.name, event_id=event.event_id, event_type=event.event_type)
    except IntegrityError:
        return JsonResponse({"ok": True, "duplicate": True})  # already handled; HePaid may retry deliveries

    if event.event_type == "virtual_account.credited":
        account = SalaryAccount.objects.filter(reference=event.account_reference).first()
        if account is not None:
            try:
                services.sync_salary_credits(account, provider)
            except ProviderError:
                # Forget the event so HePaid's retry is processed, and ask HePaid to retry
                WebhookEvent.objects.filter(event_id=event.event_id).delete()
                return JsonResponse({"ok": False}, status=503)

    if event.event_type.startswith("transfer."):
        from splits.models import SplitItem
        from splits.services import send_payout

        item = SplitItem.objects.filter(reference=event.transfer_reference).first()
        if item is not None:
            send_payout(item, provider)  # checks HePaid first, so a replayed event changes nothing
    return JsonResponse({"ok": True})
