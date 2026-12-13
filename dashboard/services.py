"""
The numbers on the dashboard. Everything is calculated from the ledger, the salary payments and the
split runs, so the dashboard can never disagree with the other pages.
"""
from datetime import date

from django.utils import timezone

from destinations.models import Wallet
from destinations.services import wallet_balance
from ledger.services import balance_of, get_salary_account
from notifications.services import next_payday
from payments.models import SalaryAccount, SalaryCredit
from splits import services as splits
from splits.models import SplitItem, SplitRule
from splits.services import allocation_summary, plan_split

CHART_MONTHS = 9


def _month_start(day, months_back=0):
    """The first day of the month `months_back` months before `day`'s month."""
    year, month = day.year, day.month - months_back
    while month < 1:
        year, month = year - 1, month + 12
    return date(year, month, 1)


def salary_balance(user):
    """Salary Account Balance: what is in the salary account now (from the ledger), and which account it is."""
    account = SalaryAccount.objects.filter(user=user, status=SalaryAccount.ACTIVE).first()
    return {
        "amount": balance_of(get_salary_account(user)),
        "masked_number": f"*****{account.account_number[-4:]}" if account else "",
        "name": user.get_full_name(),
    }


def metric_cards(user, summary):
    wallets = list(Wallet.objects.filter(user=user))
    payday = next_payday(user, timezone.localdate())
    salary_balance = balance_of(get_salary_account(user))
    allocated = summary.get("allocated") or 0
    return {
        "allocated": allocated,
        "percent": summary.get("percent"),
        "active_rules": user.split_rules.filter(status="active").count(),
        "vault_total": sum(wallet_balance(w) for w in wallets),
        "vault_count": len(wallets),
        "target_count": sum(1 for w in wallets if w.target_kobo),
        "next_split": payday,
        # Is the money for the next split already in the salary account?
        "fund_available": allocated > 0 and salary_balance >= allocated,
    }


def cash_flow(user):
    """
    The bar chart: for each of the last 9 months, what went to wallets (up, blue) and to beneficiaries
    (down, dark). Heights are a percentage of the biggest bar, so the chart fits any salary size.
    """
    today = timezone.localdate()
    start = _month_start(today, CHART_MONTHS - 1)
    items = SplitItem.objects.filter(
        execution__user=user, created_at__date__gte=start, status__in=[SplitItem.SUCCESSFUL, SplitItem.PENDING]
    )
    months = []
    for back in range(CHART_MONTHS - 1, -1, -1):
        first = _month_start(today, back)
        last = _month_start(today, back - 1) if back > 0 else None
        in_month = [i for i in items if i.created_at.date() >= first and (last is None or i.created_at.date() < last)]
        months.append({
            "label": first.strftime("%b %y"),
            "full": first.strftime("%B %Y"),
            "vaults": sum(i.amount_kobo for i in in_month if i.wallet_id),
            "transfers": sum(i.amount_kobo for i in in_month if i.beneficiary_id),
            "current": back == 0,
        })
    biggest = max([m["vaults"] for m in months] + [m["transfers"] for m in months] + [1])
    for month in months:
        month["up"] = round(month["vaults"] * 100 / biggest)
        month["down"] = round(month["transfers"] * 100 / biggest)
    # The side axis: three steps up and three down from ₦0, as in the design
    top = biggest if biggest > 1 else 0  # 1 only stands in for "no money yet"
    steps = [top, top * 2 // 3, top // 3]
    if top:
        scale = [short_naira(v) for v in steps] + ["₦0"] + [f"-{short_naira(v)}" for v in reversed(steps)]
    else:
        scale = ["", "", "", "₦0", "", "", ""]  # nothing split yet: only the zero line is labelled

    this_month = _salary_in(user, _month_start(today), None)
    last_month = _salary_in(user, _month_start(today, 1), _month_start(today))
    change = round((this_month - last_month) * 100 / last_month) if last_month else None
    return {"months": months, "this_month": this_month, "change": change, "scale": scale}


def short_naira(amount_kobo):
    """Axis labels: ₦850K, ₦1.2M, ₦0."""
    naira = amount_kobo // 100
    if naira >= 1_000_000:
        tenths = naira // 100_000  # whole numbers only, e.g. 1,250,000 -> 12 -> "1.2"
        return f"₦{tenths // 10}M" if tenths % 10 == 0 else f"₦{tenths // 10}.{tenths % 10}M"
    if naira >= 1_000:
        return f"₦{naira // 1_000}K"
    return f"₦{naira}"


def _salary_in(user, first, end):
    credits = SalaryCredit.objects.filter(salary_account__user=user, recorded_at__date__gte=first)
    if end:
        credits = credits.filter(recorded_at__date__lt=end)
    return sum(c.amount_kobo for c in credits)


def partition(user, summary):
    """
    The Salary Partition ring, from the active rules against the latest salary: the blue arc is what goes
    to wallets, the dark arc what goes to beneficiaries, and the centre what is left to spend.
    """
    baseline = summary.get("baseline")
    if not baseline:
        return {"empty": True, "vaults": 0, "transfers": 0, "left": 0, "circumference": 464.96,
                "vault_dash": 0, "transfer_dash": 0, "transfer_offset": 0}
    plan, left = plan_split(user, baseline, baseline)
    vaults = sum(p.amount_kobo for p in plan if p.will_pay and p.rule.wallet_id)
    transfers = sum(p.amount_kobo for p in plan if p.will_pay and p.rule.beneficiary_id)
    circumference = 2 * 3.14159 * 74  # the ring's radius is 74, as in the design
    vault_length = circumference * vaults / baseline
    transfer_length = circumference * transfers / baseline
    return {
        "vaults": vaults,
        "transfers": transfers,
        "left": left,
        "left_percent": left * 100 // baseline,
        "circumference": round(circumference, 2),
        "vault_dash": round(vault_length, 2),
        "transfer_dash": round(transfer_length, 2),
        "transfer_offset": round(-vault_length, 2),
    }


def onboarding(user):
    """The Complete Onboarding panel: sign up (always done here), KYC, and the setup checklist."""
    steps = [
        {"key": "signup", "title": "Signup Account", "text": "Create your Paysplit account", "done": True},
        {"key": "kyc", "title": "Complete KYC", "text": "Verify using a government-issued ID", "done": user.is_kyc_approved},
        {"key": "setup", "title": "Setup Checklist", "text": "Add salary source and set your first rule.",
         "done": user.setup_completed_at is not None},
    ]
    done = sum(1 for step in steps if step["done"])
    return {"steps": steps, "percent": done * 100 // len(steps), "complete": done == len(steps)}


def dashboard_context(user):
    summary = allocation_summary(user)
    hour = timezone.localtime().hour
    return {
        "greeting": "Good Morning" if hour < 12 else ("Good Afternoon" if hour < 17 else "Good Evening"),
        "balance": salary_balance(user),
        "cards": metric_cards(user, summary),
        "flow": cash_flow(user),
        "partition": partition(user, summary),
        "wallet_cards": [{"wallet": w, "balance": wallet_balance(w)} for w in Wallet.objects.filter(user=user)[:3]],
        "onboarding": onboarding(user),
        "latest_notifications": user.notifications.all()[:3],
        # Run Now (PRD FR-21): offered when a salary is waiting to be split and the user has active rules
        "can_run_now": splits.unsplit_salaries(user).exists()
        and SplitRule.objects.filter(user=user, status=SplitRule.ACTIVE).exists(),
        "timing": splits.salary_timing(user),
    }
