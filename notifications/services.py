"""
Telling users what happened to their money: in the app (the bell) and by email.

Events: salary received, split finished (or needs attention), a receipt for each successful disbursement,
a payout failed, the identity verification result, an upcoming split, and the monthly summary. Scheduled messages carry a key (e.g. "summary:2026-11") so a job that runs
twice never sends them twice.
"""
import calendar
import logging
from datetime import date, timedelta

from django.conf import settings
from django.core.mail import send_mail
from django.db import IntegrityError, transaction
from django.utils import timezone

from ledger.money import format_naira

from .models import Notification

logger = logging.getLogger(__name__)

REMINDER_DAYS_BEFORE = 2


def notify(user, kind, title, body, link="", key=None, email=True):
    """
    Save the notification and, after the database change is committed, email it.
    Returns the Notification, or None if one with this key was already sent.
    """
    try:
        with transaction.atomic():
            notification = Notification.objects.create(user=user, kind=kind, title=title, body=body, link=link, key=key)
    except IntegrityError:
        return None  # already sent (same key)
    if email and wants_email(user, kind):
        transaction.on_commit(lambda: _send_email(user, title, body, link))
    return notification


def wants_email(user, kind):
    """
    Optional emails follow the user's Settings (PRD FR-24); mandatory notices always go. Preferences only
    decide whether an email is sent: the in-app notification is always saved, and money moves the same.
    """
    if user.closed_at:
        return False
    field = Notification.OPTIONAL_EMAILS.get(kind)
    return getattr(user, field) if field else True


def _send_email(user, title, body, link):
    """An email failure must never undo or block the money movement, so it is logged, not raised."""
    text = f"Hi {user.first_name or 'there'},\n\n{body}\n"
    if link:
        text += f"\nView it in PaySplit: {settings.SITE_URL}{link}\n"
    text += "\nPaySplit"
    try:
        send_mail(f"PaySplit: {title}", text, None, [user.email])
    except Exception:  # SMTP errors come in many types; none of them should break the request
        logger.exception("Email to %s failed", user.email)


# ---------- Events ----------

def salary_received(credit):
    user = credit.salary_account.user
    notify(
        user, Notification.SALARY_RECEIVED, "Salary received",
        f"{format_naira(credit.amount_kobo)} from {credit.sender_name or 'your employer'} arrived in your salary account.",
        "/payments/salary-account/",
    )


def split_finished(execution):
    """Called once, when a split run has its final status."""
    paid = sum(i.amount_kobo for i in execution.items.all() if i.status == "successful")
    link = f"/split-rules/history/{execution.pk}/"
    if execution.status == "successful":
        notify(execution.user, Notification.SPLIT_COMPLETED, "Salary split completed",
               f"Your salary of {format_naira(execution.salary_kobo)} was split: {format_naira(paid)} went to your rules.", link)
    else:
        problems = [i for i in execution.items.all() if i.status in ("failed", "skipped")]
        names = ", ".join(i.destination_name for i in problems)
        notify(execution.user, Notification.SPLIT_PROBLEM, f"Salary split {execution.get_status_display().lower()}",
               f"{format_naira(paid)} of your salary went to your rules. Not paid: {names}. "
               "Money that was not sent stays in your salary account.", link)


def disbursement_receipt(item):
    """A receipt for each successful disbursement (PRD FR-24): to a wallet at once, to a beneficiary once the bank confirms."""
    notify(item.execution.user, Notification.DISBURSEMENT_RECEIPT, f"Receipt: {format_naira(item.amount_kobo)} to {item.destination_name}",
           f"{format_naira(item.amount_kobo)} was sent to {item.destination_name}. Reference {item.reference}.",
           f"/transactions/{item.reference}/", key=f"receipt:{item.reference}")


def verification_result(verification):
    """The identity verification result (PRD FR-24). Only the masked ID is mentioned, never the full number."""
    user = verification.user
    if verification.status == "approved":
        notify(user, Notification.VERIFICATION_RESULT, "Identity verified",
               "Your identity is verified. Your salary account is being set up and its number will show in PaySplit.",
               "/payments/salary-account/")
    elif verification.status in ("rejected", "action_required"):
        reason = verification.failure_reason or "We could not confirm your identity."
        notify(user, Notification.VERIFICATION_RESULT, "Identity verification needs attention",
               f"{reason} Please try the verification again.", "/kyc/identity/")


# ---------- Welcome (scope §6 transactional email: welcome/verify) ----------

def welcome(user):
    """Sent once, when the email address is verified: what PaySplit does and the next steps."""
    notify(
        user, Notification.WELCOME, "Welcome to PaySplit",
        "Your email is verified and your account is ready. Next steps: 1. complete your profile; "
        "2. verify your identity with your BVN or NIN and a selfie, which opens your dedicated salary account; "
        "3. create wallets and add the people you pay; 4. set your split rules. From then on, each salary "
        "that arrives is split automatically.",
        "/dashboard/", key="welcome",  # the key makes sure it is only ever sent once
    )


# ---------- Security alerts (scope §6: new-login/security alerts; always sent) ----------

def describe_device(user_agent):
    """A short, friendly name for the browser and system, e.g. "Chrome on Windows". Never the full header."""
    agent = user_agent or ""
    browser = next((name for key, name in [("Edg/", "Edge"), ("OPR/", "Opera"), ("Firefox/", "Firefox"),
                                           ("Chrome/", "Chrome"), ("Safari/", "Safari")] if key in agent), "a browser")
    system = next((name for key, name in [("Android", "Android"), ("iPhone", "iPhone"), ("iPad", "iPad"),
                                          ("Windows", "Windows"), ("Mac OS", "macOS"), ("Linux", "Linux")] if key in agent), "")
    return f"{browser} on {system}" if system else browser


def _when():
    return timezone.localtime().strftime("%d %b %Y at %I:%M %p").replace(" 0", " ")


def _security_page(user):
    """Where the alert's link goes: the user's own security settings, where they decide what to do.
    Nothing is changed by opening it."""
    return "/staff/settings/" if user.is_staff else "/profile/#security"


def new_sign_in(request, user):
    """Tell the user every time their account is signed in to, so an intruder is noticed quickly."""
    device = describe_device(request.META.get("HTTP_USER_AGENT"))
    notify(user, Notification.SECURITY_ALERT, "New sign-in to your account",
           f"Your PaySplit account was signed in to on {_when()} from {device}. If this was you, there is "
           "nothing to do. If it wasn't, change your password in your security settings (or use "
           "\"Forgot password\" on the sign-in page) and contact support.", _security_page(user))


def password_changed(user):
    """Tell the user their password changed (Settings or reset), in case someone else changed it."""
    notify(user, Notification.SECURITY_ALERT, "Your password was changed",
           f"The password for your PaySplit account was changed on {_when()}. If this was you, there is "
           "nothing to do. If it wasn't, use \"Forgot password\" on the sign-in page straight away "
           "and contact support.", _security_page(user))


def payout_failed(item):
    notify(item.execution.user, Notification.PAYOUT_FAILED, f"Payout to {item.destination_name} failed",
           f"{format_naira(item.amount_kobo)} to {item.destination_name} did not go through ({item.reason}). "
           "The money is back in your salary account.", f"/split-rules/history/{item.execution_id}/")


# ---------- Scheduled messages ----------

def next_payday(user, today):
    """The next date (today or later) of the user's payday day, e.g. the 28th. None if not set."""
    if not user.payday_day:
        return None
    year, month = today.year, today.month
    for _ in range(2):
        day = min(user.payday_day, calendar.monthrange(year, month)[1])  # the 31st in June is the 30th
        candidate = date(year, month, day)
        if candidate >= today:
            return candidate
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return None


def send_upcoming_reminders(today=None):
    """Two days before payday, remind users who have active rules what will happen. Returns how many were sent."""
    from accounts.models import User

    today = today or timezone.localdate()
    sent = 0
    for user in User.objects.filter(payday_day__isnull=False, split_rules__status="active").distinct():
        payday = next_payday(user, today)
        if payday is None or payday - today != timedelta(days=REMINDER_DAYS_BEFORE):
            continue
        count = user.split_rules.filter(status="active").count()
        if notify(user, Notification.UPCOMING_SPLIT, "Your salary split is coming up",
                  f"Payday is {payday:%A, %B} {payday.day}. When your salary arrives, your {count} active "
                  f"rule{'s' if count != 1 else ''} will split it automatically. Check your rules if anything has changed.",
                  "/split-rules/", key=f"reminder:{payday.isoformat()}"):
            sent += 1
    return sent


def send_monthly_summaries(today=None):
    """Early each month, a summary of last month for every user who had salary or splits. Returns how many were sent."""
    from payments.models import SalaryCredit
    from splits.models import SplitItem

    today = today or timezone.localdate()
    end = today.replace(day=1)
    start = (end - timedelta(days=1)).replace(day=1)
    sent = 0
    credits = SalaryCredit.objects.filter(recorded_at__date__gte=start, recorded_at__date__lt=end)
    for user_id in credits.values_list("salary_account__user", flat=True).distinct():
        user_credits = credits.filter(salary_account__user=user_id)
        items = SplitItem.objects.filter(execution__user=user_id, created_at__date__gte=start, created_at__date__lt=end)
        received = sum(c.amount_kobo for c in user_credits)
        to_wallets = sum(i.amount_kobo for i in items if i.status == "successful" and i.wallet_id)
        to_people = sum(i.amount_kobo for i in items if i.status == "successful" and i.beneficiary_id)
        failed = sum(1 for i in items if i.status == "failed")
        user = user_credits.first().salary_account.user
        body = (f"In {start:%B %Y} you received {format_naira(received)}. {format_naira(to_wallets)} went to your wallets "
                f"and {format_naira(to_people)} to your beneficiaries.")
        if failed:
            body += f" {failed} payout{'s' if failed != 1 else ''} failed and the money was returned."
        if notify(user, Notification.MONTHLY_SUMMARY, f"Your {start:%B} summary", body, "/transactions/",
                  key=f"summary:{start:%Y-%m}"):
            sent += 1
    return sent


def run_scheduled_jobs():
    """
    Everything that runs on a schedule (hourly), in one place. Every step is safe to repeat:
    1. reconcile salary accounts with HePaid (catches any missed webhook),
    2. check payouts still waiting for the bank,
    3. reconciliation checks (payouts waiting too long, ledger balance),
    4. upcoming-split reminders, 5. monthly summaries.
    """
    from payments import get_provider
    from payments.models import SalaryAccount
    from payments.provider import ProviderError
    from payments.services import sync_salary_credits
    from reconciliation.services import run_checks
    from splits.services import check_pending_payouts

    provider = get_provider()
    new_salaries = 0
    for account in SalaryAccount.objects.filter(status=SalaryAccount.ACTIVE):
        try:
            new_salaries += sync_salary_credits(account, provider)
        except ProviderError:
            logger.warning("Could not reconcile %s", account.reference)
    return {
        "new_salaries": new_salaries,
        "payouts_checked": check_pending_payouts(provider),
        "reconciliation": run_checks(),
        "reminders": send_upcoming_reminders(),
        "summaries": send_monthly_summaries(),
    }
