from .models import Notification


def unread_notifications(request):
    """The number on the bell, on every signed-in page."""
    if not request.user.is_authenticated:
        return {}
    return {"unread_count": Notification.objects.filter(user=request.user, read_at__isnull=True).count()}
