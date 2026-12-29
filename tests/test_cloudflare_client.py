"""The Cloudflare API client against a mock transport (no network)."""
import asyncio
import json

import httpx
import pytest

from app.cloudflare_client import CloudflareClient, CloudflareError

POLICY = {"id": "pol", "name": "Guests", "created_at": "x", "updated_at": "y", "account_id": "acct", "app_count": 1,
          "reusable": True, "approval_required": None, "include": [], "decision": "allow"}


def client(handler):
    return CloudflareClient(httpx.AsyncClient(transport=httpx.MockTransport(handler)), "acct", "secret-token")


def test_get_policy_asks_the_account_with_the_token():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"success": True, "result": POLICY})

    assert asyncio.run(client(handler).get_policy("pol")) == POLICY
    assert str(seen[0].url) == "https://api.cloudflare.com/client/v4/accounts/acct/access/policies/pol"
    assert seen[0].headers["Authorization"] == "Bearer secret-token"


def test_update_sends_everything_but_what_cloudflare_sets():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"success": True, "result": {}})

    asyncio.run(client(handler).update_policy("pol", POLICY))
    assert seen[0].method == "PUT"
    assert json.loads(seen[0].content) == {"name": "Guests", "include": [], "decision": "allow"}


@pytest.mark.parametrize("response", [httpx.Response(500, json={}), httpx.Response(200, json={"success": False, "errors": [{"message": "secret-token"}]})])
def test_an_error_names_the_status_only(response):
    with pytest.raises(CloudflareError) as e:
        asyncio.run(client(lambda r: response).get_policy("pol"))
    assert str(e.value) == f"HTTP {response.status_code}" and "secret-token" not in str(e.value)
