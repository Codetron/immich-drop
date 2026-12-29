"""Email the invite link to the addresses of an invite (standard library only)."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import smtplib
import ssl
import unicodedata
from datetime import datetime, timezone
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid, parseaddr
from pathlib import Path
from typing import Optional

from app import cf_access
from app.config import Settings

logger = logging.getLogger("immich_drop.invite_email")

TIMEOUT = 15
MAX_NAME = 60
TEMPLATE_DIR = Path(__file__).parent / "email_templates"
_CODE_RE = re.compile(r"^[a-z0-9-]+$")
_HEADERS = {"subject", "intro", "date"}
_PLACEHOLDER = re.compile(r"\{(link|expires|name|album|intro)\}")
# The code of a language is its file name; these are set by load_templates at import
TEMPLATES: dict = {}
LANGS: tuple = ()
DEFAULT_LANG = "en"


def _parse_template(path: Path) -> dict:
    """{"subjects", "intros", "date", "paragraphs"} from one `<code>.tmpl` file; ValueError names the file and the problem."""
    def bad(problem: str) -> ValueError:
        return ValueError(f"Email template {path.name}: {problem}")
    try:
        text = path.read_bytes().decode("utf-8-sig")
    except UnicodeDecodeError:
        raise bad("not UTF-8") from None
    head, _, body = text.replace("\r\n", "\n").replace("\r", "\n").partition("\n\n")
    headers = {name: [] for name in _HEADERS}
    for line in head.split("\n"):
        name, sep, value = line.partition(":")
        name = name.strip().lower()
        if not sep or name not in _HEADERS:
            raise bad(f"unknown header line {line[:30]!r}")
        headers[name].append(value.strip())
    subjects, intros, dates = headers["subject"], headers["intro"], headers["date"]
    if len(dates) > 1:
        raise bad("repeated header date")
    if not subjects or not all(subjects):
        raise bad("missing Subject")
    # Each list is tried in order; the line without placeholder is the one that always works
    for header, lines in (("Subject", subjects), ("Intro", intros)):
        if any(len(x.splitlines()) != 1 or set(_PLACEHOLDER.findall(x)) - {"name", "album"} for x in lines):
            raise bad(f"{header} is one line and may only use {{name}} and {{album}}")
        if lines and all(_PLACEHOLDER.search(x) for x in lines):
            raise bad(f"at least one {header} must have no placeholder")
    if "{intro}" in body and not intros:
        raise bad("{intro} needs an Intro line")
    paragraphs = re.split(r"\n\s*\n", body.strip())
    link = [p for p in paragraphs if "{link}" in p]
    if not link:
        raise bad("the body must contain {link}")
    if any(set(_PLACEHOLDER.findall(p)) != {"link"} for p in link):
        raise bad("the paragraph with {link} may not use other placeholders")
    return {"subjects": subjects, "intros": intros, "date": dates[0] if dates and dates[0] else "%Y-%m-%d %H:%M (%Z)", "paragraphs": paragraphs}


def load_templates(folder: Path = TEMPLATE_DIR) -> None:
    """Read every `*.tmpl` file of the folder; a bad file or no file at all raises ValueError."""
    found = {}
    for path in sorted(folder.glob("*")) if folder.is_dir() else []:
        if path.suffix.lower() != ".tmpl":
            continue
        code = path.stem.lower()
        if not _CODE_RE.match(code):
            raise ValueError(f"Email template {path.name}: the language code may only have letters, digits and hyphens")
        if code in found:
            raise ValueError(f"Email template {path.name}: two files for the language {code}")
        found[code] = _parse_template(path)
    if not found:
        raise ValueError(f"No email templates (*.tmpl) in {folder}")
    global TEMPLATES, LANGS, DEFAULT_LANG
    TEMPLATES, LANGS = found, tuple(sorted(found))
    DEFAULT_LANG = "en" if "en" in found else LANGS[0]


load_templates()
# Stricter than the invite form: whatever is in the database, a recipient never carries a header or a display name
_RECIPIENT_RE = re.compile(r"^[^@\s<>,;\"]+@[^@\s<>,;\"]+\.[^@\s<>,;\"]+$")


def clean_text(value: str) -> str:
    """One line: whitespace collapsed, control characters dropped."""
    return "".join(c for c in " ".join(value.split()) if unicodedata.category(c) != "Cc")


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
        return cf_access.parse_emails(value), {}
    items = [i if isinstance(i, dict) else {"email": i} for i in value]
    langs = {}
    for item in items:
        lang = item.get("lang")
        if lang is not None and lang not in LANGS:
            raise ValueError("invalid_language")
        if lang and isinstance(item.get("email"), str):
            langs[item["email"].strip().lower()] = lang
    emails = cf_access.parse_emails([i.get("email") for i in items])
    return emails, {e: l for e, l in langs.items() if e in emails.split(",")}


def read_info(text: Optional[str]) -> dict:
    """The stored `email_info` as {email: {"lang", "sent"}}; anything unreadable is an empty dict."""
    try:
        info = json.loads(text or "{}")
    except ValueError:
        return {}
    return info if isinstance(info, dict) else {}


def guests(emails: str, info_text: Optional[str]) -> list[dict]:
    """[{email, lang, sent}] for the addresses of an invite; missing or bad info means en and not sent."""
    info = read_info(info_text)
    out = []
    for email in filter(None, (emails or "").split(",")):
        entry = info.get(email) if isinstance(info.get(email), dict) else {}
        lang = entry.get("lang")
        out.append({"email": email, "lang": lang if lang in LANGS else DEFAULT_LANG, "sent": entry.get("sent") is True})
    return out


def expires_text(expires_at: Optional[str], lang: str) -> str:
    """The stored naive UTC date in the server's local time, in the language's Date format (C locale)."""
    return datetime.fromisoformat(expires_at).replace(tzinfo=timezone.utc).astimezone().strftime(TEMPLATES[lang]["date"])


def build_message(s: Settings, recipient: str, lang: str, link: str, expires_at: Optional[str],
                  name: str = "", album: str = "") -> EmailMessage:
    """One plain text message for one recipient; the placeholders are filled in one pass, never formatted."""
    lang = lang if lang in TEMPLATES else DEFAULT_LANG
    t = TEMPLATES[lang]
    try:
        expires = expires_text(expires_at, lang) if expires_at else None
    except ValueError:
        expires = None
    values = {"link": link, "expires": expires, "name": name or None, "album": clean_text(album) or None}

    def usable(text: str) -> bool:
        """A line or paragraph with a placeholder that has no value is left out."""
        return all(values[k] is not None for k in _PLACEHOLDER.findall(text))

    def fill(text: str) -> str:
        return _PLACEHOLDER.sub(lambda m: values[m.group(1)], text)

    def first(lines: list[str]) -> Optional[str]:
        """The first line whose placeholders all have a value, filled."""
        return next((fill(x) for x in lines if usable(x)), None)
    subject = first(t["subjects"])
    values["intro"] = first(t["intros"])
    body = "\n\n".join(fill(p) for p in t["paragraphs"] if usable(p))
    display, address = parseaddr(s.smtp_from)
    msg = EmailMessage()
    # The name of the inviter replaces the display name; the address never changes
    msg["From"] = formataddr((name or display, address))
    msg["To"] = recipient
    msg["Subject"] = subject
    msg["Date"] = formatdate(localtime=False)
    msg["Message-ID"] = make_msgid(domain=address.rsplit("@", 1)[1])
    msg.set_content(body, charset="utf-8")
    # After set_content, which drops every Content-* header
    msg["Content-Language"] = lang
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


def _send_all(s: Settings, recipients: list[tuple[str, str]], link: str, expires_at: Optional[str],
              name: str = "", album: str = "") -> list[str]:
    """Send one message per (address, language) over one connection; returns the addresses that failed."""
    try:
        server = _connect(s)
    except Exception as e:
        logger.error("Invite email: could not connect (%s)", type(e).__name__)
        return [to for to, _ in recipients]
    failed = []
    try:
        for to, lang in recipients:
            try:
                if not _RECIPIENT_RE.match(to):
                    raise ValueError("invalid recipient")
                # The envelope recipient is explicit: it never comes from the headers
                server.send_message(build_message(s, to, lang, link, expires_at, name, album), from_addr=s.smtp_sender, to_addrs=[to])
            except Exception as e:
                failed.append(to)
                logger.warning("Invite email: one recipient failed (%s)", type(e).__name__)
    finally:
        try:
            server.quit()
        except Exception:
            server.close()
    logger.info("Invite email: %d sent, %d failed", len(recipients) - len(failed), len(failed))
    return failed


async def send_invite(s: Settings, recipients: list[tuple[str, str]], link: str, expires_at: Optional[str],
                      name: str = "", album: str = "") -> list[str]:
    """Email the link to every (address, language) without blocking the loop; returns the addresses that failed."""
    try:
        return await asyncio.to_thread(_send_all, s, recipients, link, expires_at, name, album)
    except Exception as e:
        logger.error("Invite email: unexpected failure (%s)", type(e).__name__)
        return [to for to, _ in recipients]
