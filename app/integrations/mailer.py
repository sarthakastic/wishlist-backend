"""Sends email from Wisho's Gmail account, using a Google app password.

Off unless both GMAIL_ADDRESS and GMAIL_APP_PASSWORD are set.
"""
import logging
import smtplib
import ssl
import time
from dataclasses import dataclass
from email.headerregistry import Address
from email.message import EmailMessage

from app.core.config import settings

logger = logging.getLogger(__name__)

SMTP_HOST = "smtp.gmail.com"
SMTP_PORT = 465
STEP_SECONDS = 5.0
# The person is waiting for the page, so stop a batch that takes longer than this
TOTAL_SECONDS = 8.0


@dataclass
class Email:
    to: str
    subject: str
    text: str
    html: str


def is_configured() -> bool:
    return bool(settings.GMAIL_ADDRESS and settings.GMAIL_APP_PASSWORD)


def _message(email: Email) -> EmailMessage:
    message = EmailMessage()
    message["From"] = Address("Wisho", addr_spec=settings.GMAIL_ADDRESS)
    message["To"] = Address(addr_spec=email.to)
    message["Subject"] = email.subject
    message.set_content(email.text)
    message.add_alternative(email.html, subtype="html")
    return message


def send(emails: list[Email]) -> list[bool]:
    """Sends each email over one connection; says which were accepted. Never raises."""
    sent = [False] * len(emails)
    deadline = time.monotonic() + TOTAL_SECONDS
    try:
        with smtplib.SMTP_SSL(
            SMTP_HOST, SMTP_PORT, timeout=STEP_SECONDS, context=ssl.create_default_context()
        ) as smtp:
            smtp.login(settings.GMAIL_ADDRESS, settings.GMAIL_APP_PASSWORD)
            for index, email in enumerate(emails):
                if time.monotonic() > deadline:
                    logger.warning("email batch stopped: too slow")
                    break
                try:
                    smtp.send_message(_message(email))
                    sent[index] = True
                except (smtplib.SMTPResponseException, smtplib.SMTPRecipientsRefused, ValueError) as error:
                    logger.warning("email not sent: %s", type(error).__name__)
    # The error's text can include addresses, so only its type and code are logged
    except (OSError, smtplib.SMTPException, ValueError) as error:
        logger.error(
            "email failed: %s %s", type(error).__name__, getattr(error, "smtp_code", "")
        )
    return sent
