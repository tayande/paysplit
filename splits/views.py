from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from audit.models import AuditLog
from audit.services import record

from . import services
from .forms import SplitRuleForm
from .models import SplitExecution, SplitItem, SplitRule

RULES_PER_PAGE = 10
FILTERS = [("all", "All"), ("active", "Active"), ("paused", "Paused"), ("draft", "Draft")]


def _rules_context(request):
    """Everything the Split Rules page shows: the allocation card and one page of rules."""
    rules = SplitRule.objects.filter(user=request.user).select_related("wallet", "beneficiary")
    rule_filter = request.GET.get("status", "all")
    if rule_filter in ("active", "paused", "draft"):
        rules = rules.filter(status=rule_filter)
    else:
        rule_filter = "all"
    search = request.GET.get("q", "").strip()
    if search:
        rules = rules.filter(
            Q(name__icontains=search) | Q(wallet__name__icontains=search) | Q(beneficiary__name__icontains=search)
        )

    page = Paginator(rules, RULES_PER_PAGE).get_page(request.GET.get("page"))
    rows = [{"rule": rule, "this_month": services.allocated_this_month(rule)} for rule in page.object_list]
    return {
        "summary": services.allocation_summary(request.user),
        "rows": rows,
        "page": page,
        "page_range": page.paginator.get_elided_page_range(page.number, on_each_side=2, on_ends=1),
        "rule_filter": rule_filter,
        "filters": FILTERS,
        "search": search,
        "unsplit": services.unsplit_salaries(request.user).first(),
        "timing": services.salary_timing(request.user),
        "activation_block": services.activation_block(request.user),
    }


def _rule_for(request, pk):
    """A rule of the signed-in user only; anyone else's is a 404."""
    return get_object_or_404(SplitRule.objects.select_related("wallet", "beneficiary"), pk=pk, user=request.user)


@login_required
def rules_view(request):
    return render(request, "splits/rules.html", _rules_context(request))


@login_required
def rule_create_view(request):
    """
    Create Split Rule, in up to two steps (PRD FR-14, FR-16):
    - "Save as Draft" saves it straight away; a draft never runs.
    - "Review and Activate" shows the review (name, destination, category, method, value, priority);
      only "Confirm and Activate" there makes it active. Activation needs approved identity verification,
      checked here on the server (FR-06), so a direct request cannot skip it.
    Opened from a wallet or beneficiary ("Create Rule"), that destination is already chosen.
    """
    initial = {}
    if request.GET.get("wallet"):
        initial = {"destination_type": "wallet", "wallet": request.GET["wallet"]}
    elif request.GET.get("beneficiary"):
        initial = {"destination_type": "beneficiary", "beneficiary": request.GET["beneficiary"]}
    form = SplitRuleForm(request.POST or None, user=request.user, initial=initial)
    action = request.POST.get("action")

    if request.method == "POST" and action != "edit" and form.is_valid():
        if action == "draft":
            rule = services.save_rule(request.user, form.cleaned_data, SplitRule.DRAFT)
            record(AuditLog.RULE_CREATED, request=request, details=f"{rule.name}: {rule.method_display} (Draft)")
            messages.success(request, f"{rule.name} saved as a draft. It will not run until you activate it.")
            return redirect("splits:rules")
        block = services.activation_block(request.user)
        if block:
            form.add_error(None, block)
        elif form.check_percent_total(SplitRule.ACTIVE):
            if action == "activate":  # confirmed on the review step
                rule = services.save_rule(request.user, form.cleaned_data, SplitRule.ACTIVE)
                record(AuditLog.RULE_CREATED, request=request, details=f"{rule.name}: {rule.method_display} (Active)")
                messages.success(request, f"{rule.name} is active. It runs on your next salary.")
                return redirect("splits:rules")
            context = _rules_context(request)  # action "review": show the review step
            context.update({"review_rule": services.rule_from_data(request.user, form.cleaned_data), "review_form": form})
            return render(request, "splits/rules.html", context)

    context = _rules_context(request)
    context["rule_form"] = form
    return render(request, "splits/rules.html", context)


@login_required
def rule_detail_view(request, pk):
    """
    One rule (PRD FR-17): its complete configuration and every time it ran, newest first, with the
    edit, pause/resume and delete actions. Run records stay even if the rule is later edited.
    """
    rule = _rule_for(request, pk)
    runs = rule.items.select_related("execution").order_by("-created_at")[:50]
    return render(request, "splits/rule_detail.html", {
        "rule": rule, "runs": runs, "this_month": services.allocated_this_month(rule),
        "activation_block": services.activation_block(request.user),
    })


@login_required
def rule_activate_view(request, pk):
    """
    Activate a draft (or paused) rule: GET shows the same review as a new rule, POST confirms it
    (PRD FR-16). Blocked on the server until identity verification is approved (FR-06).
    """
    rule = _rule_for(request, pk)
    if rule.status == SplitRule.ACTIVE:
        return redirect("splits:rule_detail", pk=rule.pk)
    block = services.activation_block(request.user, rule)
    if block:
        messages.error(request, block)
        return redirect("splits:rules")
    if request.method == "POST":
        total = services.active_percent_total(request.user, exclude=rule) + (rule.percent or 0)
        if total > 100:
            messages.error(request, f"{rule.name} cannot be activated: your active percentage rules would add up to {total.normalize():f}%.")
            return redirect("splits:rules")
        rule.status = SplitRule.ACTIVE
        rule.save(update_fields=["status", "updated_at"])
        record(AuditLog.RULE_ACTIVATED, request=request, details=rule.name)
        messages.success(request, f"{rule.name} is active. It runs on your next salary.")
        return redirect("splits:rules")
    context = _rules_context(request)
    context["review_rule"] = rule
    return render(request, "splits/rules.html", context)


@login_required
def rule_edit_view(request, pk):
    """Edit Split Rule: the status stays as it was (pause or activate with the row's own button)."""
    rule = _rule_for(request, pk)
    form = SplitRuleForm(request.POST or None, user=request.user, rule=rule)
    if request.method == "POST" and form.is_valid() and form.check_percent_total(rule.status):
        services.save_rule(request.user, form.cleaned_data, rule.status, rule=rule)
        record(AuditLog.RULE_UPDATED, request=request, details=f"{rule.name}: {rule.method_display}")
        messages.success(request, f"{rule.name} updated.")
        return redirect("splits:rules")

    context = _rules_context(request)
    context.update({"rule_form": form, "edit_rule": rule})
    return render(request, "splits/rules.html", context)


@login_required
@require_POST
def rule_toggle_view(request, pk):
    """
    The pause / play button: an active rule is paused; a draft goes to the review step first (FR-16);
    a paused rule (already reviewed once) is resumed. Resuming also needs approved verification (FR-06).
    """
    rule = _rule_for(request, pk)
    if rule.status == SplitRule.DRAFT:
        return redirect("splits:rule_activate", pk=rule.pk)
    if rule.status == SplitRule.ACTIVE:
        rule.status = SplitRule.PAUSED
        messages.success(request, f"{rule.name} is paused. It will be skipped until you activate it again.")
    else:
        block = services.activation_block(request.user, rule)
        if block:
            messages.error(request, block)
            return redirect("splits:rules")
        total = services.active_percent_total(request.user, exclude=rule) + (rule.percent or 0)
        if total > 100:
            messages.error(request, f"{rule.name} cannot be activated: your active percentage rules would add up to {total.normalize():f}%.")
            return redirect("splits:rules")
        rule.status = SplitRule.ACTIVE
        messages.success(request, f"{rule.name} is active.")
    rule.save(update_fields=["status", "updated_at"])
    action = AuditLog.RULE_ACTIVATED if rule.status == SplitRule.ACTIVE else AuditLog.RULE_PAUSED
    record(action, request=request, details=rule.name)
    return redirect("splits:rules")


@login_required
def rule_delete_view(request, pk):
    """Delete asks first. Past splits keep their history; only the rule goes."""
    rule = _rule_for(request, pk)
    if request.method == "POST":
        name = rule.name
        rule.delete()
        record(AuditLog.RULE_DELETED, request=request, details=name)
        messages.success(request, f"{name} deleted.")
        return redirect("splits:rules")
    context = _rules_context(request)
    context["delete_rule"] = rule
    return render(request, "splits/rules.html", context)


@login_required
def run_now_view(request):
    """
    Run Now: split a salary that has not been split yet (e.g. rules were added after it arrived).
    GET shows the preview: what each rule would get, without moving money. POST runs it.
    """
    credit = services.unsplit_salaries(request.user).first()  # the oldest salary not split yet
    if credit is None:
        messages.info(request, "Every salary you have received has already been split.")
        return redirect("splits:rules")

    if request.method == "POST":
        execution = services.split_salary(credit, SplitExecution.RUN_NOW)
        if execution is None:
            messages.error(request, "You have no active rules to run. Activate a rule first.")
            return redirect("splits:rules")
        messages.success(request, "Your salary has been split.")
        return redirect("splits:execution", pk=execution.pk)

    plan, left = services.plan_split(request.user, credit.amount_kobo, services.available_for(credit))
    context = _rules_context(request)
    context["run_now"] = {"credit": credit, "plan": plan, "left": left}
    return render(request, "splits/rules.html", context)


@login_required
def history_view(request):
    """Split history (PRD FR-20): every run, newest first, with what went to wallets and beneficiaries and what was left."""
    executions = SplitExecution.objects.filter(user=request.user).select_related("salary_credit").prefetch_related("items")
    page = Paginator(executions, RULES_PER_PAGE).get_page(request.GET.get("page"))
    rows = [{"execution": e, **services.execution_totals(e)} for e in page.object_list]
    return render(request, "splits/history.html", {
        "page": page,
        "rows": rows,
        "page_range": page.paginator.get_elided_page_range(page.number, on_each_side=2, on_ends=1),
    })


@login_required
@require_POST
def execution_check_view(request, pk):
    """"Check payouts": ask HePaid about this run's payouts still waiting for the bank."""
    execution = get_object_or_404(SplitExecution, pk=pk, user=request.user)
    provider = services.get_provider()
    for item in execution.items.filter(status=SplitItem.PENDING):
        services.send_payout(item, provider)
    execution.refresh_from_db()
    if execution.status == SplitExecution.PENDING:
        messages.info(request, "Some payouts are still waiting for the bank. Check again in a minute.")
    else:
        messages.success(request, "Payouts checked.")
    return redirect("splits:execution", pk=execution.pk)


@login_required
def execution_view(request, pk):
    """One run: each rule, how much, and what happened (paid, waiting for the bank, skipped or failed)."""
    execution = get_object_or_404(SplitExecution.objects.select_related("salary_credit"), pk=pk, user=request.user)
    items = execution.items.all()
    totals = services.execution_totals(execution)
    paid = totals["to_wallets"] + totals["to_beneficiaries"]
    return render(request, "splits/execution.html", {"execution": execution, "items": items, "paid": paid, **totals})
