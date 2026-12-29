"""Email the link of an invite: its guests and their languages, the texts, the SMTP send and the sent state."""

from __future__ import annotations

import logging
from typing import Optional

from app import invites, mailer, templates
from app.config import Settings

logger = logging.getLogger("immich_drop.invite_mail")


async def email_invite(s: Settings, token: str, link: str, addresses: list[str], expires_at: Optional[str]) -> list[str]:
    """Email the link to these addresses of the invite, each in its stored language, and record the ones that got it.

    Returns the addresses that failed.
    """
    album, sender = invites.mail_context(token)
    lang = {g["email"]: g["lang"] for g in invites.guests_of(token)}
    mails = []
    for address in addresses:
        subject, body, used = templates.render(lang.get(address, templates.DEFAULT_LANG), link, expires_at, sender, album)
        mails.append(mailer.Mail(address, subject, body, used, sender))
    failed = await mailer.send(s, mails)
    try:
        invites.update_guests(token, sent=[a for a in addresses if a not in failed])
    except Exception as e:
        # The emails are out: a failed note must not look like a failed send
        logger.error("Invite email: could not save the sent state (%s)", type(e).__name__)
    return failed
