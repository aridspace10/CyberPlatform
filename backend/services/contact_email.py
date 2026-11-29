"""Send clearly structured contact reports through a configured SMTP service."""

import smtplib
import ssl
from datetime import datetime, timezone
from email.message import EmailMessage
from uuid import uuid4

from config import load_settings


class EmailNotConfigured(Exception):
    pass


def send_contact_report(report) -> str:
    settings = load_settings()
    host = settings.smtp_host
    sender = settings.contact_from
    recipient = settings.contact_to
    username = settings.smtp_username
    password = settings.smtp_password
    security = settings.smtp_security

    if not all((host, sender, recipient)) or bool(username) != bool(password):
        raise EmailNotConfigured("Contact email settings are incomplete")
    port = settings.smtp_port
    reference = f"CP-{uuid4().hex[:10].upper()}"
    category = report.category.value
    received_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    message = EmailMessage()
    message["From"] = sender
    message["To"] = recipient
    message["Reply-To"] = report.email
    message["Subject"] = f"[CyberPlatform][{category}] {report.subject} ({reference})"
    message["X-CyberPlatform-Category"] = category
    message["X-CyberPlatform-Reference"] = reference
    message.set_content(
        "\n".join(
            [
                f"Reference: {reference}",
                f"Category: {category}",
                f"Received (UTC): {received_at}",
                f"Name: {report.name}",
                f"Reply email: {report.email}",
                f"Subject: {report.subject}",
                "",
                "WHAT HAPPENED",
                report.description,
                "",
                "STEPS TO REPRODUCE",
                report.steps or "Not provided",
                "",
                "EXPECTED RESULT",
                report.expected or "Not provided",
                "",
                "ACTUAL RESULT / ERROR MESSAGE",
                report.actual or "Not provided",
                "",
                f"Page or feature: {report.page or 'Not provided'}",
                f"Device and browser: {report.device or 'Not provided'}",
            ]
        )
    )

    context = ssl.create_default_context()
    if security == "ssl":
        connection = smtplib.SMTP_SSL(host, port, timeout=10, context=context)
    else:
        connection = smtplib.SMTP(host, port, timeout=10)
    with connection as smtp:
        if security == "starttls":
            smtp.starttls(context=context)
        if username:
            smtp.login(username, password)
        smtp.send_message(message)
    return reference
