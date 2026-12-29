"""The invite link is the same when the invite is created and in the list."""
import pytest

from conftest import login


@pytest.mark.parametrize("base, expected", [
    ("https://drop.example.com/", "https://drop.example.com"),
    ("", "http://testserver"),
])
def test_list_and_create_return_the_same_link(client, settings, base, expected):
    settings.public_base_url = base
    login(client)
    created = client.post("/api/invites", json={"maxUses": -1}).json()
    assert created["absoluteUrl"] == f"{expected}/invite/{created['token']}"
    assert client.get("/api/invites").json()["items"][0]["absoluteUrl"] == created["absoluteUrl"]
