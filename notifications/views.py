import hmac

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from . import services
from .models import Notification


@login_required
def notifications_view(request):
    """The bell: newest first. Opening the page marks them read."""
    notifications = Notification.objects.filter(user=request.user)
    page = Paginator(notifications, 20).get_page(request.GET.get("page"))
    unread_ids = [n.pk for n in page.object_list if n.read_at is None]
    response = render(request, "notifications/list.html", {
        "page": page,
        "page_range": page.paginator.get_elided_page_range(page.number, on_each_side=2, on_ends=1),
        "unread_ids": unread_ids,
    })
    Notification.objects.filter(pk__in=unread_ids).update(read_at=timezone.now())
    return response


@login_required
@require_POST
def mark_all_read_view(request):
    Notification.objects.filter(user=request.user, read_at__isnull=True).update(read_at=timezone.now())
    return redirect("notifications:list")


@csrf_exempt
@require_POST
def run_jobs_view(request):
    """
    The scheduler (a GitHub Actions workflow, hourly) calls this with `Authorization: Bearer <JOBS_SECRET>`.
    Without the right secret it does nothing. Each job is safe to repeat.
    """
    secret = settings.JOBS_SECRET
    given = request.headers.get("Authorization", "").removeprefix("Bearer ")
    if not secret or not hmac.compare_digest(given, secret):
        return JsonResponse({"ok": False}, status=403)
    return JsonResponse({"ok": True, **services.run_scheduled_jobs()})
