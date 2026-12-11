from functools import wraps

from django.http import Http404
from django.shortcuts import redirect


def staff_required(view):
    """
    Staff pages only. Not signed in: go to the staff sign-in. Signed in but not staff: "not found",
    so the staff area does not even admit it exists (least privilege, PRD 8.8).
    """
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect("staff:login")
        if not request.user.is_staff:
            raise Http404
        return view(request, *args, **kwargs)

    return wrapper
