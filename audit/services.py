"""One function the rest of the app calls to write to the audit log."""
from .models import AuditLog


def record(action, actor=None, target_user=None, details="", request=None):
    """
    Write one audit log row.
    actor: who did it; left empty for the system (splits, payouts). If a request is given and no actor,
    the signed-in person is the actor. The request also gives the IP address.
    """
    if actor is None and request is not None and request.user.is_authenticated:
        actor = request.user
    return AuditLog.objects.create(
        actor=actor,
        action=action,
        target_user=target_user,
        details=details[:300],
        ip_address=request.META.get("REMOTE_ADDR") if request is not None else None,
    )
