"""Site-wide views: the server error page and the API documentation."""
from django.conf import settings
from django.http import FileResponse, HttpResponseServerError
from django.shortcuts import redirect, render
from django.templatetags.static import static
from django.views.decorators.http import require_GET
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


# ---------- API documentation (scope: "the API documented (OpenAPI)") ----------

OPENAPI_FILE = settings.BASE_DIR / "docs" / "openapi.yaml"


@require_GET
def openapi_view(request):
    """The OpenAPI document itself (docs/openapi.yaml in the repository), for tools such as Swagger or Postman."""
    return FileResponse(open(OPENAPI_FILE, "rb"), content_type="application/yaml; charset=utf-8")


@require_GET
def api_docs_view(request):
    """The same document shown as a readable, clickable page (Swagger UI)."""
    return render(request, "api_docs.html")


def favicon_view(request):
    """Browsers and search engines ask for /favicon.ico directly; send them to the PaySplit icon."""
    return redirect(static("img/favicon.ico"), permanent=True)
