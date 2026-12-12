"""
Health check (scope §6 "Observability"). Render (or any uptime monitor) calls /health/ every few seconds:
200 means the app and its database are working; 503 means something is down, so Render can restart
the app or stop sending users to it. It says only "ok" or "error": no versions, settings or data.
"""
import logging

from django.db import connection
from django.http import JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

logger = logging.getLogger(__name__)


def database_ok():
    """Ask the database the simplest possible question. Any failure means it is not usable."""
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            return cursor.fetchone() == (1,)
    except Exception:  # every kind of database error means "down"; the details go to the logs
        logger.exception("Health check: database not reachable")
        return False


@never_cache
@require_GET
def health_view(request):
    database = database_ok()
    status = "ok" if database else "error"
    return JsonResponse({"status": status, "database": "ok" if database else "error"}, status=200 if database else 503)
