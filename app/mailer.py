"""Send plain text email over SMTP (standard library only)."""

from __future__ import annotations

import asyncio
import logging
import re
import smtplib
import ssl
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid, parseaddr

from app.config import Settings

logger = logging.getLogger("immich_drop.mailer")

TIMEOUT = 15
# Stricter than parse_emails on purpose: the rows are not trusted here, and an angle bracket or a quote would
# become part of the envelope address or turn the header into a display name
_RECIPIENT_RE = re.compile(r"^[^@\s<>,;\"]+@[^@\s<>,;\"]+\.[^@\s<>,;\"]+$")


@dataclass
class Mail:
    """One ready message: where it goes and what it says."""
    to: str
    subject: str
    body: str
    lang: str
    # Replaces the display name of SMTP_FROM; the address never changes
    sender_name: str = ""


def build_message(s: Settings, mail: Mail) -> EmailMessage:
    """The plain text message for one recipient."""
    display, address = parseaddr(s.smtp_from)
    msg = EmailMessage()
    msg["From"] = formataddr((mail.sender_name or display, address))
    msg["To"] = mail.to
    msg["Subject"] = mail.subject
    msg["Date"] = formatdate(localtime=False)
    msg["Message-ID"] = make_msgid(domain=address.rsplit("@", 1)[1])
    msg.set_content(mail.body, charset="utf-8")
    # After set_content, which drops every Content-* header
    msg["Content-Language"] = mail.lang
    return msg


def _connect(s: Settings) -> smtplib.SMTP:
    """Open and authenticate one connection; certificates are always verified."""
    context = ssl.create_default_context()
    # The container hostname is not a usable EHLO name
    ehlo = s.smtp_sender.rsplit("@", 1)[1]
    if s.smtp_security == "tls":
        server = smtplib.SMTP_SSL(s.smtp_host, s.smtp_port, local_hostname=ehlo, timeout=TIMEOUT, context=context)
    else:
        server = smtplib.SMTP(s.smtp_host, s.smtp_port, local_hostname=ehlo, timeout=TIMEOUT)
    try:
        if s.smtp_security == "starttls":
            server.starttls(context=context)
        if s.smtp_username:
            server.login(s.smtp_username, s.smtp_password)
    except BaseException:
        server.close()
        raise
    return server


def _send_all(s: Settings, mails: list[Mail]) -> list[str]:
    """Send one message per mail over one connection; returns the addresses that failed."""
    try:
        server = _connect(s)
    except Exception as e:
        logger.error("Invite email: could not connect (%s)", type(e).__name__)
        return [m.to for m in mails]
    failed = []
    try:
        for mail in mails:
            try:
                if not _RECIPIENT_RE.match(mail.to):
                    raise ValueError("invalid recipient")
                # The envelope recipient is explicit: it never comes from the headers
                server.send_message(build_message(s, mail), from_addr=s.smtp_sender, to_addrs=[mail.to])
            except Exception as e:
                failed.append(mail.to)
                logger.warning("Invite email: one recipient failed (%s)", type(e).__name__)
    finally:
        try:
            server.quit()
        except Exception:
            server.close()
    logger.info("Invite email: %d sent, %d failed", len(mails) - len(failed), len(failed))
    return failed


async def send(s: Settings, mails: list[Mail]) -> list[str]:
    """Send the mails without blocking the loop; returns the addresses that failed."""
    try:
        return await asyncio.to_thread(_send_all, s, mails)
    except Exception as e:
        logger.error("Invite email: unexpected failure (%s)", type(e).__name__)
        return [m.to for m in mails]
