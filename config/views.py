"""Site-wide views: the server error page."""
from django.http import HttpResponseServerError
from django.template import loader

from config.logging import current_request_id


def server_error(request):
    """
    The 500 page, with the request id so a user can quote it to support and we can find the exact log
    lines and Sentry error. Rendered without context processors (no database queries), in case the
    database is what failed.
    """
    html = loader.get_template("500.html").render({"request_id": current_request_id()})
    return HttpResponseServerError(html)
