"""
"Download my data" (scope §6 "Data & privacy": user data export). Everything PaySplit holds about the
signed-in user, as one JSON file they can keep or take elsewhere.

What is left out on purpose: passwords (only a one-way hash is stored, and it is not exported), the full
BVN/NIN (never stored, only the masked form), selfies (never stored), and beneficiaries' full account
numbers (shown masked: they belong to other people). Amounts are given in naira text and in kobo.
"""
from django.utils import timezone

from profiles.photos import photo_url

from destinations.models import Beneficiary, Wallet
from destinations.services import wallet_balance
from kyc.models import KycVerification
from ledger.money import format_naira
from notifications.models import Notification
from payments.models import SalaryAccount
from splits.models import SplitExecution, SplitRule
from transactions import services as transaction_services

from .services import account_id


def _money(kobo):
    return None if kobo is None else {"naira": format_naira(kobo), "kobo": kobo}


def _time(value):
    return timezone.localtime(value).isoformat(timespec="seconds") if value else None


def build_export(user):
    """A plain dictionary of the user's data, ready to be written as JSON."""
    account = SalaryAccount.objects.filter(user=user).first()
    entries = transaction_services.entries_for(user)
    return {
        "about_this_file": "Your PaySplit data, exported at your request. Beneficiary account numbers are "
                           "masked; passwords and full BVN/NIN are never stored, so they are not included.",
        "exported_at": _time(timezone.now()),
        "profile": {
            "account_id": account_id(user),
            "first_name": user.first_name,
            "last_name": user.last_name,
            "email": user.email,
            "profile_photo": photo_url(user, 256) or None,
            "phone_number": user.phone_number,
            "country": user.country,
            "member_since": _time(user.date_joined),
            "identity_verification_status": user.get_kyc_status_display(),
            "employer": user.employer,
            "expected_monthly_salary": _money(user.expected_salary_kobo),
            "expected_payday_day_of_month": user.payday_day,
            "password_last_changed": _time(user.password_changed_at),
            "email_preferences": {
                "salary_received": user.email_salary_received,
                "disbursement_receipts": user.email_receipts,
                "upcoming_split_reminders": user.email_reminders,
                "monthly_summary": user.email_monthly_summary,
            },
        },
        "identity_verifications": [
            {"id_type": v.get_id_type_display(), "id_number": v.id_number_masked, "status": v.get_status_display(),
             "submitted_at": _time(v.created_at)}
            for v in KycVerification.objects.filter(user=user)
        ],
        "salary_account": None if account is None else {
            "bank": account.bank_name, "account_number": account.account_number,
            "account_name": account.account_name, "status": account.get_status_display(),
        },
        "wallets": [
            {"name": w.name, "category": w.get_category_display(), "description": w.description,
             "target": _money(w.target_kobo), "balance": _money(wallet_balance(w)), "created_at": _time(w.created_at),
             "removed": w.archived_at is not None}
            for w in Wallet.all_objects.filter(user=user)
        ],
        "beneficiaries": [
            {"name": b.name, "bank": b.bank_name, "account_number": b.masked_account_number,
             "category": b.get_category_display(), "archived": b.archived_at is not None, "created_at": _time(b.created_at)}
            for b in Beneficiary.objects.filter(user=user)
        ],
        "split_rules": [
            {"name": r.name, "destination": r.destination.name,
             "destination_type": "wallet" if r.wallet_id else "beneficiary",
             "method": r.get_amount_type_display(), "value": r.method_display, "priority": r.priority,
             "status": r.get_status_display(), "created_at": _time(r.created_at)}
            for r in SplitRule.objects.filter(user=user).select_related("wallet", "beneficiary")
        ],
        "split_history": [
            {"date": _time(e.created_at), "salary": _money(e.salary_kobo), "status": e.get_status_display(),
             "items": [{"destination": i.destination_name, "amount": _money(i.amount_kobo), "status": i.get_status_display(),
                        "reference": i.reference, "reason": i.reason} for i in e.items.all()]}
            for e in SplitExecution.objects.filter(user=user).prefetch_related("items")
        ],
        "transactions": [
            {"reference": row["reference"], "date": _time(row["date"]), "description": row["description"],
             "category": row["kind"], "status": row["status_label"], "amount": _money(row["amount_kobo"])}
            for row in transaction_services.describe(entries, user)
        ],
        "notifications": [
            {"title": n.title, "message": n.body, "sent_at": _time(n.created_at), "read": n.read_at is not None}
            for n in Notification.objects.filter(user=user).order_by("-created_at")
        ],
    }
