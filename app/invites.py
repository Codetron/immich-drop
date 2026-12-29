"""Invites as stored in the database: their state, their guests and what the invite email needs."""

from __future__ import annotations

from contextlib import closing
from datetime import datetime
from typing import Optional

from app import db, templates
from app.utils import clean_text, parse_emails

MAX_NAME = 60


def usable_emails() -> set[str]:
    """Emails of the guests of invites that are not disabled, expired or exhausted (a claimed one-time invite stays usable)."""
    with closing(db.connect()) as conn:
        rows = conn.execute(
            "SELECT g.email, i.expires_at, i.max_uses, COALESCE(i.used_count,0) FROM invite_guests g "
            "JOIN invites i ON i.token = g.invite_token WHERE COALESCE(i.disabled,0) = 0"
        ).fetchall()
    now = datetime.utcnow()
    emails: set[str] = set()
    for email, expires_at, max_uses, used in rows:
        try:
            if expires_at and now > datetime.fromisoformat(expires_at):
                continue
            if max_uses is not None and max_uses != 1 and 0 <= max_uses <= used:
                continue
        except (TypeError, ValueError):
            # A value that cannot be compared must never let an email in
            continue
        emails.add(email)
    return emails


def allows(token: str, email: str) -> Optional[bool]:
    """Whether this email is a guest of the invite; None when there is no such invite (a share key, for instance)."""
    with closing(db.connect()) as conn:
        row = conn.execute(
            "SELECT EXISTS(SELECT 1 FROM invite_guests WHERE invite_token = ? AND email = ?) FROM invites WHERE token = ?",
            (token, email, token),
        ).fetchone()
    return None if row is None else bool(row[0])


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


def parse_guests(value) -> list[dict]:
    """[{"email", "lang"}] (sorted, lowercase; lang None when not given) from a list of strings or {"email", "lang"} items, or a string.

    Raises ValueError with the error key: invalid_emails, emails_required or invalid_language.
    """
    if not isinstance(value, list):
        return [{"email": e, "lang": None} for e in parse_emails(value).split(",")]
    items = [i if isinstance(i, dict) else {"email": i} for i in value]
    langs = {}
    for item in items:
        lang = item.get("lang")
        if lang is not None and lang not in templates.LANGS:
            raise ValueError("invalid_language")
        if lang and isinstance(item.get("email"), str):
            langs[item["email"].strip().lower()] = lang
    return [{"email": e, "lang": langs.get(e)} for e in parse_emails([i.get("email") for i in items]).split(",")]


def _guest(email: str, lang: Optional[str], sent: int) -> dict:
    """A stored guest; a language that has no template any more (or none) is the default one."""
    return {"email": email, "lang": lang if lang in templates.LANGS else templates.DEFAULT_LANG, "sent": bool(sent)}


def save_guests(cur, token: str, guest_list: list[dict], sender_name: str) -> None:
    """Store the guests of a new invite (none sent yet) and the inviter's name."""
    cur.executemany("INSERT INTO invite_guests (invite_token, email, lang) VALUES (?,?,?)", [(token, g["email"], g["lang"]) for g in guest_list])
    cur.execute("UPDATE invites SET sender_name = ? WHERE token = ?", (sender_name or None, token))


def set_guests(cur, token: str, owner_user_id: str, guest_list: list[dict]) -> Optional[list[str]]:
    """Make these the guests of the invite: known ones keep their state (and their language unless a new one is given), new ones are not sent.

    Returns the addresses that were not guests before, or None when the invite is not this owner's.
    """
    if not cur.execute("SELECT 1 FROM invites WHERE token = ? AND owner_user_id = ?", (token, owner_user_id)).fetchone():
        return None
    known = {r[0] for r in cur.execute("SELECT email FROM invite_guests WHERE invite_token = ?", (token,))}
    wanted = {g["email"] for g in guest_list}
    cur.executemany("DELETE FROM invite_guests WHERE invite_token = ? AND email = ?", [(token, e) for e in known - wanted])
    cur.executemany(
        "INSERT INTO invite_guests (invite_token, email, lang) VALUES (?,?,?) "
        "ON CONFLICT (invite_token, email) DO UPDATE SET lang = COALESCE(excluded.lang, lang)",
        [(token, g["email"], g["lang"]) for g in guest_list],
    )
    return [g["email"] for g in guest_list if g["email"] not in known]


def remove_guests(token: str, owner_user_id: str, addresses: list[str]) -> None:
    """Take these addresses off an invite (undoing an add that Cloudflare did not accept)."""
    with closing(db.connect()) as conn:
        conn.executemany(
            "DELETE FROM invite_guests WHERE invite_token = ? AND email = ? "
            "AND invite_token IN (SELECT token FROM invites WHERE token = ? AND owner_user_id = ?)",
            [(token, a, token, owner_user_id) for a in addresses],
        )
        conn.commit()


def guests_by_token(tokens: list[str]) -> dict[str, list[dict]]:
    """{token: [{email, lang, sent}]} for these invites, sorted by address."""
    out: dict[str, list[dict]] = {t: [] for t in tokens}
    with closing(db.connect()) as conn:
        rows = conn.execute(
            f"SELECT invite_token, email, lang, sent FROM invite_guests WHERE invite_token IN ({','.join('?' * len(tokens))}) ORDER BY email",
            tokens,
        ).fetchall()
    for token, email, lang, sent in rows:
        out[token].append(_guest(email, lang, sent))
    return out


def guests_of(token: str) -> list[dict]:
    """[{email, lang, sent}] of an invite."""
    return guests_by_token([token])[token]


def update_guests(token: str, langs: Optional[dict] = None, sent: Optional[list] = None) -> None:
    """Save languages and mark addresses as sent; addresses that are not guests of the invite are ignored."""
    with closing(db.connect()) as conn:
        conn.executemany("UPDATE invite_guests SET lang = ? WHERE invite_token = ? AND email = ?", [(l, token, a) for a, l in (langs or {}).items()])
        conn.executemany("UPDATE invite_guests SET sent = 1 WHERE invite_token = ? AND email = ?", [(token, a) for a in sent or []])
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
            "SELECT max_uses, used_count, expires_at, COALESCE(claimed,0), COALESCE(disabled,0) "
            "FROM invites WHERE token = ? AND owner_user_id = ?", (token, owner_user_id)
        ).fetchone()
    if not row:
        return None
    return {"expires_at": row[2], "active": invite_status(*row, datetime.utcnow())[2], "guests": guests_of(token)}
