from functools import wraps

from django.http import Http404
from django.shortcuts import redirect


def staff_required(view):
    """
    Staff pages only. Not signed in: go to the staff sign-in. Signed in but not staff: "not found",
    so the staff area does not even admit it exists (least privilege, PRD FR-29 and 11.1).
    """
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect("staff:login")
        if not request.user.is_staff:
            raise Http404
        return view(request, *args, **kwargs)

    return wrapper


# Addresses a signed-in staff account may still open outside /staff/
STAFF_ALLOWED_PREFIXES = ("/staff/", "/admin/", "/static/", "/health/", "/api/", "/favicon.ico")


class KeepStaffOnStaffPages:
    """
    The admin dashboard is separate from the customer dashboard (PRD FR-29, 10.6). A signed-in staff
    account that opens a customer page is sent to the staff overview, so staff never use the app as a
    customer by mistake. Customers are kept out of /staff/ by staff_required.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = request.user
        if user.is_authenticated and user.is_staff and not request.path.startswith(STAFF_ALLOWED_PREFIXES):
            return redirect("staff:overview")
        return self.get_response(request)
