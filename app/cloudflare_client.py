"""The Cloudflare API calls the app makes: read and replace one Access policy."""

from __future__ import annotations

import httpx

API = "https://api.cloudflare.com/client/v4"
TIMEOUT = 10
# Set by Cloudflare: a PUT with them is refused or ignored
_READ_ONLY = {"id", "created_at", "updated_at", "account_id", "app_count", "reusable"}


class CloudflareError(Exception):
    """The API answered with an error (message holds no secret); `refused` when retrying the same request will not help."""

    def __init__(self, message: str, refused: bool = False):
        super().__init__(message)
        self.refused = refused


def _result(resp: httpx.Response) -> dict:
    """The `result` of a successful API response; the HTTP status and `success` must both be good."""
    ok = resp.status_code == 200 and resp.json().get("success") is True
    if not ok:
        # Another 4xx is an answer to this request; a 5xx or 429 is Cloudflare being unable to answer it
        refused = 400 <= resp.status_code < 500 and resp.status_code != 429
        raise CloudflareError(f"HTTP {resp.status_code}", refused)
    return resp.json()["result"]


class CloudflareClient:
    """Access policies of one account, with the API token of that account."""

    def __init__(self, http: httpx.AsyncClient, account_id: str, api_token: str):
        self._http = http
        self._account_id = account_id
        self._headers = {"Authorization": f"Bearer {api_token}"}

    def _url(self, policy_id: str) -> str:
        return f"{API}/accounts/{self._account_id}/access/policies/{policy_id}"

    async def get_policy(self, policy_id: str) -> dict:
        """The policy as Cloudflare holds it."""
        return _result(await self._http.get(self._url(policy_id), headers=self._headers, timeout=TIMEOUT))

    async def update_policy(self, policy_id: str, policy: dict) -> None:
        """Replace the policy (PUT replaces it all); the fields Cloudflare sets itself are left out."""
        body = {k: v for k, v in policy.items() if k not in _READ_ONLY and v is not None}
        _result(await self._http.put(self._url(policy_id), headers=self._headers, json=body, timeout=TIMEOUT))
