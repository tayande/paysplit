"""
Error tracking with Sentry (scope §6 "Observability"). When something crashes, Sentry records the error
type, the code line that failed, the page and the request id, and emails us. It is switched on only
when the SENTRY_DSN setting is present, so the app runs the same without it (tests, laptops).

Privacy (scope §6 "no sensitive data"): no user details, cookies, form bodies, query strings, database
values or code variables are sent, and error messages are masked the same way as our logs. Each error
carries only the user's numeric id and the request id, which match our own log lines.
"""
import sentry_sdk

from config.logging import mask

# What Sentry may collect automatically: as little as possible
PRIVATE_DATA_COLLECTION = {
    "user_info": False,  # no email, username or IP address
    "cookies": {"mode": "off"},
    "http_bodies": [],  # never form data (passwords, BVN/NIN, account numbers)
    "url_query_params": {"mode": "off"},
    "http_headers": {"request": {"mode": "denylist"}},  # Authorization, Cookie and similar are removed
    "database_query_data": False,
    "stack_frame_variables": False,  # code variables can hold personal data
}


def scrub(event, hint):
    """Mask secrets and personal data in the error text before it leaves our server."""
    for exception in (event.get("exception") or {}).get("values", []):
        if exception.get("value"):
            exception["value"] = mask(exception["value"])
    if isinstance(event.get("message"), str):
        event["message"] = mask(event["message"])
    logentry = event.get("logentry") or {}
    if logentry.get("message"):
        logentry["message"] = mask(logentry["message"])
        logentry.pop("params", None)  # the raw values put into the message
    return event


def init_sentry(dsn, environment, traces_sample_rate=0.0):
    """Start Sentry. Called from settings.py only when SENTRY_DSN is set."""
    sentry_sdk.init(
        dsn=dsn,
        environment=environment,
        data_collection=PRIVATE_DATA_COLLECTION,
        before_send=scrub,
        traces_sample_rate=traces_sample_rate,  # 0 = errors only (enough for the free plan)
    )


def tag_request(request_id, user_id):
    """Put the request id and user id on any error from this request, to match our log lines."""
    sentry_sdk.set_tag("request_id", request_id)
    sentry_sdk.set_tag("user_id", user_id or "anonymous")
