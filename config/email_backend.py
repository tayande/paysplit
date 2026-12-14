"""Django email backend for Brevo's HTTPS transactional email API."""
import base64
import logging
from email.utils import parseaddr

import requests
from django.conf import settings
from django.core.mail.backends.base import BaseEmailBackend

logger = logging.getLogger(__name__)

BREVO_EMAIL_URL = "https://api.brevo.com/v3/smtp/email"


def _address(value):
    """Convert an address (possibly with a display name) to Brevo's address shape."""
    name, email = parseaddr(value or "")
    address = {"email": email}
    if name:
        address["name"] = name
    return address


def _attachment_payload(attachment):
    """Convert Django's attachment formats to Brevo's base64 attachment format."""
    if isinstance(attachment, tuple):
        filename, content = attachment[:2]
        mimetype = attachment[2] if len(attachment) > 2 else None
    else:
        filename = attachment.get_filename()
        content = attachment.get_payload(decode=True) or attachment.get_payload()
        mimetype = attachment.get_content_type()

    if isinstance(content, str):
        content = content.encode()
    result = {"name": filename, "content": base64.b64encode(content).decode("ascii")}
    if mimetype:
        result["contentType"] = mimetype
    return result


class BrevoEmailBackend(BaseEmailBackend):
    """Send Django EmailMessage objects through Brevo over HTTPS.

    Delivery failures are logged and reported as a zero-send result. Returning a failure
    instead of raising keeps email outages from turning unrelated web requests into 500s.
    """

    def send_messages(self, email_messages):
        if not email_messages:
            return 0

        api_key = getattr(settings, "BREVO_API_KEY", "")
        if not api_key:
            logger.error("Brevo email delivery skipped: BREVO_API_KEY is not configured")
            return 0

        sent = 0
        for message in email_messages:
            if not message.recipients():
                continue

            sender = _address(message.from_email or settings.DEFAULT_FROM_EMAIL)
            payload = {
                "sender": sender,
                "to": [_address(address) for address in message.recipients()],
                "subject": message.subject,
                "textContent": message.body,
            }

            html_body = next(
                (content for content, mimetype in reversed(getattr(message, "alternatives", ()))
                 if mimetype == "text/html"),
                None,
            )
            if html_body is not None:
                payload["htmlContent"] = html_body

            reply_to = getattr(message, "reply_to", None)
            if reply_to:
                payload["replyTo"] = _address(reply_to[0])

            if message.attachments:
                payload["attachment"] = [_attachment_payload(item) for item in message.attachments]

            try:
                response = requests.post(
                    BREVO_EMAIL_URL,
                    headers={
                        "accept": "application/json",
                        "api-key": api_key,
                        "content-type": "application/json",
                    },
                    json=payload,
                    timeout=(5, 20),
                )
                response.raise_for_status()
            except requests.RequestException as error:
                status = getattr(getattr(error, "response", None), "status_code", None)
                logger.warning(
                    "Brevo email delivery failed (HTTP %s): %s",
                    status or "unavailable",
                    error,
                )
                continue

            sent += 1

        return sent
