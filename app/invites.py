"""Invites as stored in the database: their state, their guests and what the invite email needs."""

from __future__ import annotations

import json
from contextlib import closing
from datetime import datetime
from typing import Optional

from app import db, templates
from app.utils import clean_text, parse_emails

MAX_NAME = 60


def usable_emails() -> set[str]:
    """Emails of invites that are not disabled, expired or exhausted (a claimed one-time invite stays usable)."""
    with closing(db.connect()) as conn:
        rows = conn.execute(
            "SELECT emails, expires_at, max_uses, COALESCE(used_count,0) FROM invites "
            "WHERE COALESCE(disabled,0) = 0 AND COALESCE(emails,'') != ''"
        ).fetchall()
    now = datetime.utcnow()
    emails: set[str] = set()
    for value, expires_at, max_uses, used in rows:
        try:
            if expires_at and now > datetime.fromisoformat(expires_at):
                continue
            if max_uses is not None and max_uses != 1 and 0 <= max_uses <= used:
                continue
        except (TypeError, ValueError):
            # A value that cannot be compared must never let an email in
            continue
        emails.update(value.split(","))
    return emails


def invite_status(max_uses, used_count, expires_at, claimed, disabled, now: datetime):
    """(max_uses as int, remaining uses or None, active, inactive reason) of an invite row."""
    try:
        max_uses_int = int(max_uses) if max_uses is not None else -1
    except Exception:
        max_uses_int = -1
    remaining = None
    try:
        if max_uses_int >= 0:
            remaining = int(max_uses_int) - int(used_count or 0)
    except Exception:
        remaining = None
    expired = False
    if expires_at:
        try:
            expired = now > datetime.fromisoformat(expires_at)
        except Exception:
            # As in usable_emails: a date that cannot be read must not keep an invite alive
            expired = True
    inactive_reason = None
    active = True
    if (max_uses_int == 1 and claimed) or (remaining is not None and remaining <= 0):
        active = False
        inactive_reason = "claimed" if max_uses_int == 1 else "exhausted"
    if expired:
        active = False
        inactive_reason = inactive_reason or "expired"
    try:
        if int(disabled) == 1:
            active = False
            inactive_reason = "disabled"
    except Exception:
        pass
    return max_uses_int, remaining, active, inactive_reason


def parse_sender_name(value) -> str:
    """The inviter's name for the email ("" for none); raises ValueError("invalid_sender_name")."""
    if value is not None and not isinstance(value, str):
        raise ValueError("invalid_sender_name")
    name = clean_text(value or "")
    if len(name) > MAX_NAME:
        raise ValueError("invalid_sender_name")
    return name


def parse_guests(value) -> tuple[str, dict]:
    """(`emails` as stored, {email: lang}) from a list of strings or {"email", "lang"} items, or a comma string.

    Raises ValueError with the error key: invalid_emails, emails_required or invalid_language.
    """
    if not isinstance(value, list):
        return parse_emails(value), {}
    items = [i if isinstance(i, dict) else {"email": i} for i in value]
    langs = {}
    for item in items:
        lang = item.get("lang")
        if lang is not None and lang not in templates.LANGS:
            raise ValueError("invalid_language")
        if lang and isinstance(item.get("email"), str):
            langs[item["email"].strip().lower()] = lang
    emails = parse_emails([i.get("email") for i in items])
    return emails, {e: l for e, l in langs.items() if e in emails.split(",")}


def guests(emails: str, info_text: Optional[str]) -> list[dict]:
    """[{email, lang, sent}] for the addresses of an invite; missing or bad `email_info` means the default language, not sent."""
    try:
        info = json.loads(info_text or "{}")
    except ValueError:
        info = {}
    info = info if isinstance(info, dict) else {}
    out = []
    for email in filter(None, (emails or "").split(",")):
        entry = info.get(email) if isinstance(info.get(email), dict) else {}
        lang = entry.get("lang")
        out.append({
            "email": email, "lang": lang if lang in templates.LANGS else templates.DEFAULT_LANG, "sent": entry.get("sent") is True,
        })
    return out


def _dump(guest_list: list[dict]) -> str:
    return json.dumps({g["email"]: {"lang": g["lang"], "sent": g["sent"]} for g in guest_list})


def save_guests(cur, token: str, emails: str, langs: dict, sender_name: str) -> None:
    """Store the addresses of a new invite with their languages (none sent yet) and the inviter's name."""
    new = [{"email": e, "lang": langs.get(e, templates.DEFAULT_LANG), "sent": False} for e in emails.split(",") if e]
    cur.execute("UPDATE invites SET emails = ?, email_info = ?, sender_name = ? WHERE token = ?", (emails, _dump(new), sender_name or None, token))


def merge_guests(cur, token: str, owner_user_id: str, emails: str, langs: dict) -> list[str]:
    """Set the addresses of an invite: known ones keep their language and state unless a new language is given; new ones are default, not sent.

    Returns the addresses that were not on the invite before.
    """
    row = cur.execute("SELECT COALESCE(emails,''), email_info FROM invites WHERE token = ? AND owner_user_id = ?", (token, owner_user_id)).fetchone()
    if not row:
        return []
    old = {g["email"]: g for g in guests(*row)}
    merged = []
    for e in emails.split(","):
        g = old.get(e, {"lang": templates.DEFAULT_LANG, "sent": False})
        merged.append({"email": e, "lang": langs.get(e, g["lang"]), "sent": g["sent"]})
    cur.execute("UPDATE invites SET emails = ?, email_info = ? WHERE token = ?", (emails, _dump(merged), token))
    return [e for e in emails.split(",") if e not in old]


def remove_guests(token: str, owner_user_id: str, addresses: list[str]) -> None:
    """Take these addresses off an invite (undoing an add that Cloudflare did not accept)."""
    with closing(db.connect()) as conn:
        row = conn.execute("SELECT COALESCE(emails,''), email_info FROM invites WHERE token = ? AND owner_user_id = ?", (token, owner_user_id)).fetchone()
        if row:
            kept = [g for g in guests(*row) if g["email"] not in addresses]
            conn.execute("UPDATE invites SET emails = ?, email_info = ? WHERE token = ?", (",".join(g["email"] for g in kept), _dump(kept), token))
            conn.commit()


def guests_of(token: str) -> list[dict]:
    """[{email, lang, sent}] of an invite."""
    with closing(db.connect()) as conn:
        row = conn.execute("SELECT COALESCE(emails,''), email_info FROM invites WHERE token = ?", (token,)).fetchone()
    return guests(*row) if row else []


def update_guests(token: str, langs: Optional[dict] = None, sent: Optional[list] = None) -> None:
    """Save languages and mark addresses as sent in one write transaction; addresses not on the invite are ignored."""
    with closing(db.connect()) as conn:
        # Two sends at once queue here instead of overwriting each other's update
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT COALESCE(emails,''), email_info FROM invites WHERE token = ?", (token,)).fetchone()
        if row:
            current = guests(*row)
            for g in current:
                g["lang"] = (langs or {}).get(g["email"], g["lang"])
                g["sent"] = g["sent"] or g["email"] in (sent or [])
            conn.execute("UPDATE invites SET email_info = ? WHERE token = ?", (_dump(current), token))
        conn.commit()


def mail_context(token: str) -> tuple[str, str]:
    """(album name, inviter's name) of an invite, "" for none."""
    with closing(db.connect()) as conn:
        row = conn.execute("SELECT COALESCE(album_name,''), COALESCE(sender_name,'') FROM invites WHERE token = ?", (token,)).fetchone()
    return row or ("", "")


def mailable(token: str, owner_user_id: str) -> Optional[dict]:
    """What the send route needs of an invite of this owner: {expires_at, active, guests}; None when it is not theirs."""
    with closing(db.connect()) as conn:
        row = conn.execute(
            "SELECT max_uses, used_count, expires_at, COALESCE(claimed,0), COALESCE(disabled,0), COALESCE(emails,''), email_info "
            "FROM invites WHERE token = ? AND owner_user_id = ?", (token, owner_user_id)
        ).fetchone()
    if not row:
        return None
    max_uses, used_count, expires_at, claimed, disabled, emails, email_info = row
    active = invite_status(max_uses, used_count, expires_at, claimed, disabled, datetime.utcnow())[2]
    return {"expires_at": expires_at, "active": active, "guests": guests(emails, email_info)}
