import pytest

from conftest import login


@pytest.mark.parametrize("method, kwargs", [("get", {}), ("post", {"json": {"name": "Trip"}})])
def test_albums_need_a_login(client, immich, method, kwargs):
    r = getattr(client, method)("/api/albums", **kwargs)
    assert (r.status_code, r.json()) == (401, {"error": "unauthorized"})
    assert immich.requests == []


def test_logged_in_user_lists_and_creates_albums(client, immich):
    login(client)
    assert client.get("/api/albums").json() == [{"id": "al1", "albumName": "Trip"}]
    assert client.post("/api/albums", json={"name": "New"}).status_code != 401
