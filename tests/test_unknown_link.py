"""Immich answers 401 both to a link that does not exist and to one with a password; the guest must see the difference."""

import httpx
import pytest


@pytest.fixture
def immich_says(client):
    """Make the shared-link lookup answer 401 with this message."""
    from app import app as app_module

    def answer(message):
        app_module.app.state.httpx_client = httpx.AsyncClient(
            transport=httpx.MockTransport(lambda r: httpx.Response(401, json={"message": message})))
    return answer


def upload(client):
    return client.post("/api/upload", data={"item_id": "i1", "session_id": "s1", "invite_token": "gone"},
                       files={"file": ("a.jpg", b"\xff\xd8\xff\xe0" + b"\x00" * 100)})


def test_a_link_that_does_not_exist_is_not_found(client, immich_says):
    immich_says("Invalid share key")
    r = client.get("/api/invite/gone")
    assert r.status_code == 404 and r.json() == {"error": "not_found"}
    assert upload(client).json()["error"] == "invalid_invite"


def test_a_link_with_a_password_still_asks_for_it(client, immich_says):
    immich_says("Password required")
    assert client.get("/api/invite/gone").json()["passwordRequired"] is True
    assert upload(client).json()["error"] == "invite_password_required"
