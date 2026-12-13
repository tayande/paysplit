"""
Structured logging (scope §6 "Observability" and "Data & privacy").

Every log line is one JSON object, for example:
  {"time": "2026-12-12T16:05:01+01:00", "level": "INFO", "logger": "audit", "message": "Salary split finished",
   "request_id": "3f2a9c1e5b7d4a60", "user_id": 12, "path": "/split-rules/run/"}

JSON lines can be searched and filtered in Render's log viewer (e.g. all lines for one request_id).
Before a line is written, anything sensitive is masked: BVN/NIN and account numbers, phone numbers,
email addresses, API keys and passwords. So the logs never hold personal or secret data.

How the request_id and user_id get onto each line: RequestContextMiddleware gives every request a
short random id (also sent back in the X-Request-ID header), and RequestContextFilter copies it and the
signed-in user's id onto each log record made while that request is handled.
"""
import contextvars
import json
import logging
import re
import uuid
from datetime import datetime, timezone

from django.conf import settings

# The current request's id and user id. Context variables keep each request's values separate.
_request_id = contextvars.ContextVar("request_id", default="")
_user_id = contextvars.ContextVar("user_id", default=None)
_path = contextvars.ContextVar("path", default="")

# What gets masked before a line is written, in this order.
_SECRETS = [
    (re.compile(r"\b(hp_(?:test|live)_sk_|whsec_|sk_(?:test|live)_)[A-Za-z0-9_-]+"), r"\1[hidden]"),  # API keys
    (re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._~+/=-]+"), r"\1 [hidden]"),  # Authorization headers
    (re.compile(r"(?i)(\"?(?:password|passwd|secret|token|api_key)\"?\s*[:=]\s*)\"?[^\s,\"}]+"), r"\1[hidden]"),
]
_PERSONAL = [
    # Emails: keep the first letter and the domain, e.g. a***@example.com
    (re.compile(r"\b([A-Za-z0-9])[A-Za-z0-9._%+-]*@([A-Za-z0-9.-]+\.[A-Za-z]{2,})\b"), r"\1***@\2"),
    # Phone numbers in +234... form: keep the last 2 digits
    (re.compile(r"\+\d{7,12}(\d{2})\b"), r"+***\1"),
    # Runs of 10 or more digits (BVN/NIN are 11, account numbers 10): keep the last 4
    (re.compile(r"\b\d{6,}(\d{4})\b"), r"******\1"),
]


def current_request_id():
    """The id of the request being handled now ("" outside a request), e.g. for the error page."""
    return _request_id.get()


def mask(text):
    """Hide secrets and personal data in a piece of text (used on every log message)."""
    for pattern, replacement in _SECRETS + _PERSONAL:
        text = pattern.sub(replacement, text)
    return text


class RequestContextFilter(logging.Filter):
    """Adds the current request id, user id and path to every log record."""

    def filter(self, record):
        record.request_id = _request_id.get()
        record.user_id = _user_id.get()
        record.path = _path.get()
        return True


class JsonFormatter(logging.Formatter):
    """Writes each record as one line of JSON, with sensitive data masked."""

    def format(self, record):
        line = {
            "time": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(timespec="seconds"),
            "level": record.levelname,
            "logger": record.name,
            "message": mask(record.getMessage()),
        }
        for field in ("request_id", "user_id", "path", "actor_id", "target_user_id"):
            value = getattr(record, field, None)
            if value:
                line[field] = value
        if record.exc_info:
            # The error type and the code lines that failed, masked too (Sentry gets the full detail)
            line["error"] = mask(self.formatException(record.exc_info))
        return json.dumps(line, ensure_ascii=False)


class RequestContextMiddleware:
    """
    Gives every request a short random id and remembers who made it, for the log lines written while
    it runs. Placed after AuthenticationMiddleware so the signed-in user is known.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request_id = uuid.uuid4().hex[:16]
        user = getattr(request, "user", None)
        tokens = (
            _request_id.set(request_id),
            _user_id.set(user.pk if user is not None and user.is_authenticated else None),
            _path.set(request.path),
        )
        if settings.SENTRY_DSN:
            from config.sentry import tag_request

            tag_request(request_id, _user_id.get())
        try:
            response = self.get_response(request)
        finally:
            _request_id.reset(tokens[0])
            _user_id.reset(tokens[1])
            _path.reset(tokens[2])
        response["X-Request-ID"] = request_id  # lets a user or tester quote the id of a failed request
        return response
