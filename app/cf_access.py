"""
Cloudflare Access: verify the guest identity and keep the include list of one
reusable Access policy equal to the emails of the usable invites.
"""

from __future__ import annotations

import asyncio
import logging
from functools import lru_cache
from typing import Optional

import httpx
import jwt

from app import invites
from app.cloudflare_client import CloudflareClient, CloudflareError
from app.config import Settings

logger = logging.getLogger("immich_drop.cf_access")

_lock = asyncio.Lock()
# Last list pushed by this process; None forces the next push
_last: Optional[tuple] = None
# Why the last sync failed, as the API error key: Cloudflare did not answer, or it refused the change
_failure = "access_sync_failed"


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
    except Exception as e:
        # A token that is not valid is worth a trace; its content and the email are not
        logger.warning("Access token refused (%s)", type(e).__name__)
        return None


async def verified_email(request, s: Settings) -> Optional[str]:
    """Verified email from the Access header (never the cookie), or None."""
    token = request.headers.get("Cf-Access-Jwt-Assertion")
    if not token:
        return None
    # PyJWKClient fetches the keys with blocking I/O
    return await asyncio.to_thread(_verify, token, s.cf_access_team_domain, s.cf_access_aud)


def failure_key() -> str:
    """The error key for the last failed sync."""
    return _failure


async def sync_policy(client: httpx.AsyncClient, s: Settings) -> bool:
    """Make the policy's include list admins + usable invites (PUT replaces it all); False when it failed."""
    global _last, _failure
    # The set is read under the lock so concurrent changes never push a stale list
    async with _lock:
        admins = {e.strip().lower() for e in s.cf_access_admin_emails.split(",") if e.strip()}
        cloudflare = CloudflareClient(client, s.cf_account_id, s.cf_api_token)
        try:
            emails = tuple(sorted(admins | invites.usable_emails()))
            if emails == _last:
                return True
            policy = await cloudflare.get_policy(s.cf_access_policy_id)
            # Everything else is sent back as read, so no setting of the policy is lost
            policy["include"] = [{"email": {"email": e}} for e in emails]
            await cloudflare.update_policy(s.cf_access_policy_id, policy)
        except Exception as e:
            # A failed PUT may still have applied: forget the last list so the retry pushes again
            _last = None
            _failure = "access_sync_refused" if isinstance(e, CloudflareError) and e.refused else "access_sync_failed"
            logger.error("Access policy sync failed: %s", e if isinstance(e, CloudflareError) else type(e).__name__)
            return False
        _last = emails
        return True
