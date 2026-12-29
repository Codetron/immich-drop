"""The email texts: one `<code>.tmpl` file per language, filled in for one invite."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from app.utils import clean_text

TEMPLATE_DIR = Path(__file__).parent / "email_templates"
_CODE_RE = re.compile(r"^[a-z0-9-]+$")
_HEADERS = {"subject", "intro", "date"}
_PLACEHOLDER = re.compile(r"\{(link|expires|name|album|intro)\}")
_ANY_BRACES = re.compile(r"\{(\w+)\}")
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
    # A misspelled placeholder would go out as it is, in the middle of the email
    for word in _ANY_BRACES.findall("\n".join(subjects + intros) + "\n" + body):
        if not _PLACEHOLDER.fullmatch("{" + word + "}"):
            raise bad(f"unknown placeholder {{{word}}}")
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


def expires_text(expires_at: Optional[str], lang: str) -> str:
    """The stored naive UTC date in the server's local time, in the language's Date format (C locale)."""
    return datetime.fromisoformat(expires_at).replace(tzinfo=timezone.utc).astimezone().strftime(TEMPLATES[lang]["date"])


def render(lang: str, link: str, expires_at: Optional[str], name: str = "", album: str = "") -> tuple[str, str, str]:
    """(subject, body, language used) of the invite email; the placeholders are filled in one pass, never formatted."""
    lang = lang if lang in TEMPLATES else DEFAULT_LANG
    t = TEMPLATES[lang]
    try:
        expires = expires_text(expires_at, lang) if expires_at else None
    except (ValueError, OverflowError):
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
    return subject, body, lang
