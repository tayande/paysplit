from reconciliation.services import open_alerts


def open_alert_count(request):
    """The number on the staff bell (open reconciliation alerts), on every page for staff accounts only."""
    user = getattr(request, "user", None)
    if not (user and user.is_authenticated and user.is_staff):
        return {}
    return {"staff_alert_count": open_alerts().count()}
