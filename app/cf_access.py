"""
Cloudflare Access: verify the guest identity and keep the include list of one
reusable Access policy equal to the emails of the usable invites.
"""

from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime
from functools import lru_cache
from typing import Optional

import httpx
import jwt

from app import db
from app.config import Settings

logger = logging.getLogger("immich_drop.cf_access")

API = "https://api.cloudflare.com/client/v4"
# Set by Cloudflare: a PUT with them is refused or ignored
_READ_ONLY = {"id", "created_at", "updated_at", "account_id", "app_count", "reusable"}
_EMAIL_RE = re.compile(r"^[^@\s,;]+@[^@\s,;]+\.[^@\s,;]+$")
_lock = asyncio.Lock()
# Last list pushed by this process; None forces the next push
_last: Optional[tuple] = None


class CloudflareError(Exception):
    """The API answered with an error (message holds no secret)."""


@lru_cache
def _jwks(team: str) -> jwt.PyJWKClient:
    """One cached key client per team domain; it refetches when a key id is unknown."""
    return jwt.PyJWKClient(f"https://{team}/cdn-cgi/access/certs", timeout=5)


def _verify(token: str, team: str, aud: str) -> Optional[str]:
    """Lowercased email of a valid Access token, else None."""
    try:
        key = _jwks(team).get_signing_key_from_jwt(token)
        claims = jwt.decode(
            token, key, algorithms=["RS256"], audience=aud, issuer=f"https://{team}",
            options={"require": ["exp", "iat", "iss", "aud"]},
        )
        return claims["email"].strip().lower() or None
    except Exception:
        return None


async def verified_email(request, s: Settings) -> Optional[str]:
    """Verified email from the Access header (never the cookie), or None."""
    token = request.headers.get("Cf-Access-Jwt-Assertion")
    if not token:
        return None
    # PyJWKClient fetches the keys with blocking I/O
    return await asyncio.to_thread(_verify, token, s.cf_access_team_domain, s.cf_access_aud)


def parse_emails(value) -> str:
    """Normalise a list or comma/space separated string to a sorted, lowercase comma list."""
    items = re.split(r"[\s,;]+", value) if isinstance(value, str) else [] if value is None else value
    if not isinstance(items, list) or not all(isinstance(e, str) for e in items):
        raise ValueError("invalid_emails")
    emails = {e.strip().lower() for e in items if e.strip()}
    if not emails:
        raise ValueError("emails_required")
    if not all(_EMAIL_RE.match(e) for e in emails):
        raise ValueError("invalid_emails")
    return ",".join(sorted(emails))


def usable_emails() -> set[str]:
    """Emails of invites that are not disabled, expired or exhausted (a claimed one-time invite stays usable)."""
    conn = db.connect()
    try:
        rows = conn.execute(
            "SELECT emails, expires_at, max_uses, COALESCE(used_count,0) FROM invites "
            "WHERE COALESCE(disabled,0) = 0 AND COALESCE(emails,'') != ''"
        ).fetchall()
    finally:
        conn.close()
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


def _api_result(resp: httpx.Response) -> dict:
    """The `result` of a successful API response; the HTTP status and `success` must both be good."""
    ok = resp.status_code == 200 and resp.json().get("success") is True
    if not ok:
        raise CloudflareError(f"HTTP {resp.status_code}")
    return resp.json()["result"]


async def sync_policy(client: httpx.AsyncClient, s: Settings) -> bool:
    """Make the policy's include list admins + usable invites (PUT replaces it all); False when it failed."""
    global _last
    # The set is read under the lock so concurrent changes never push a stale list
    async with _lock:
        admins = {e.strip().lower() for e in s.cf_access_admin_emails.split(",") if e.strip()}
        url = f"{API}/accounts/{s.cf_account_id}/access/policies/{s.cf_access_policy_id}"
        headers = {"Authorization": f"Bearer {s.cf_api_token}"}
        try:
            emails = tuple(sorted(admins | usable_emails()))
            if emails == _last:
                return True
            policy = _api_result(await client.get(url, headers=headers, timeout=10))
            # Everything else is sent back as read, so no setting of the policy is lost
            body = {k: v for k, v in policy.items() if k not in _READ_ONLY and v is not None}
            body["include"] = [{"email": {"email": e}} for e in emails]
            _api_result(await client.put(url, headers=headers, json=body, timeout=10))
        except Exception as e:
            # A failed PUT may still have applied: forget the last list so the retry pushes again
            _last = None
            logger.error("Access policy sync failed: %s", e if isinstance(e, CloudflareError) else type(e).__name__)
            return False
        _last = emails
        return True
