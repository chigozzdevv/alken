"""Authenticated email transport and password reset delivery."""

import logging
import os
import secrets
import smtplib
import ssl
from email.errors import MessageError
from email.headerregistry import Address
from email.message import EmailMessage
from urllib.parse import urlsplit

from .accounts import fingerprint

DELIVERY_ERRORS = (OSError, ValueError, MessageError, IndexError)


def mail_path(kind, token):
    if kind == "reset":
        return f"/recover#token={token}"
    if kind == "confirm":
        return f"/confirm-notifications#token={token}"
    return "/dashboard/schedules"


def _content(kind, url):
    if kind in {"reset", "confirm"}:
        if kind == "reset":
            subject = "Reset your Alken password"
            prompt = "Use this link to choose a new password for your Alken account."
        else:
            subject = "Confirm your Alken schedule emails"
            prompt = "Confirm that you want an email when a schedule is ready or unavailable."
        return subject, (
            f"{prompt}\n\n{url}\n\n"
            "The link expires in 30 minutes and works once. "
            "If you didn't request this, you can ignore this email.\n"
        )
    subject = {
        "delivered": "Your Alken schedule is ready",
        "unavailable": "An Alken schedule is unavailable",
    }[kind]
    return subject, (
        f"{subject}. Sign in to see the details.\n\n{url}\n\n"
        "You can turn off schedule emails in Notifications.\n"
    )


def _mailbox(value):
    address = Address(addr_spec=value)
    if not address.domain or not address.username or address.addr_spec != value:
        raise ValueError("expected a single email address")
    return address


def smtp_sender():
    host = os.getenv("ALKEN_SMTP_HOST")
    if not host:
        return None
    try:
        origin = os.environ["ALKEN_WEB_ORIGIN"].rstrip("/")
        url = urlsplit(origin)
        if (
            url.scheme != "https"
            or not url.hostname
            or url.username is not None
            or origin != "https://" + url.netloc
            or url.port == 0
            or any(c.isspace() or c == "\\" for c in origin)
        ):
            raise ValueError
        port = int(os.getenv("ALKEN_SMTP_PORT", "587"))
        sender = _mailbox(os.environ["ALKEN_SMTP_FROM"])
        username = os.environ["ALKEN_SMTP_USER"]
        password = os.environ["ALKEN_SMTP_PASSWORD"]
        if not username or not password or not 0 < port <= 65535:
            raise ValueError
    except (KeyError, ValueError, MessageError, IndexError):
        logging.getLogger(__name__).error("Invalid email configuration")
        return None
    context = ssl.create_default_context()

    def send(email, token, *, kind="reset", message_id=None):
        subject, body = _content(kind, origin + mail_path(kind, token))
        message = EmailMessage()
        message["Subject"] = subject
        message["From"] = Address("Alken", sender.username, sender.domain)
        message["To"] = _mailbox(email)
        if message_id:
            message["Message-ID"] = f"<{message_id}@{sender.domain}>"
        message.set_content(body)
        if port == 465:
            client = smtplib.SMTP_SSL(host, port, timeout=10, context=context)
        else:
            client = smtplib.SMTP(host, port, timeout=10)
        with client as smtp:
            if port != 465:
                smtp.starttls(context=context)
            smtp.login(username, password)
            smtp.send_message(message, from_addr=sender.addr_spec, to_addrs=[email])

    return send


def send_next(service, sender):
    now = service.now()
    with service.store.connection(write=True) as db:
        db.execute("DELETE FROM password_resets WHERE expires<=? OR user IS NULL", (now,))
        item = db.execute(
            """SELECT r.id,r.user,r.attempts,u.email FROM password_resets r
            JOIN users u ON u.id=r.user WHERE r.next_at<=? ORDER BY r.next_at,r.id LIMIT 1""",
            (now,),
        ).fetchone()
        if item is None:
            return
        token = secrets.token_urlsafe(32)
        digest = fingerprint("reset/" + token)
        db.execute(
            "UPDATE password_resets SET digest=?,next_at=NULL,attempts=attempts+1 WHERE id=?",
            (digest, item["id"]),
        )
    try:
        sender(item["email"], token)
    except DELIVERY_ERRORS:
        # Provider errors can include recipients and message bodies.
        logging.getLogger(__name__).warning("Password reset email delivery failed")
        retry = service.now() + 30 * (item["attempts"] + 1) if item["attempts"] < 2 else None
        with service.store.connection(write=True) as db:
            db.execute(
                "UPDATE password_resets SET digest=NULL,next_at=? WHERE digest=?",
                (retry, digest),
            )
        return
    with service.store.connection(write=True) as db:
        db.execute(
            "DELETE FROM password_resets WHERE user=? AND id<?",
            (item["user"], item["id"]),
        )
