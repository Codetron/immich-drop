import pytest

from conftest import login


@pytest.mark.parametrize("path, body", [
    ("/api/upload/url", {"url": "https://example.com/a.jpg"}),
    ("/api/upload/urls", {"urls": ["https://example.com/a.jpg"]}),
])
def test_url_routes_are_disabled_for_everyone(client, settings, add_invite, path, body):
    settings.social_media_uploads = False
    add_invite("tok", allow_url_uploads=1)
    login(client)
    for extra in ({}, {"invite_token": "tok"}):
        r = client.post(path, json={**body, **extra})
        assert (r.status_code, r.json()) == (403, {"error": "url_uploads_disabled"})


def test_disabled_routes_do_not_consume_the_invite(client, settings, add_invite):
    from app import db
    settings.social_media_uploads = False
    add_invite("once", max_uses=1, allow_url_uploads=1)
    client.post("/api/upload/url", json={"url": "https://example.com/a.jpg", "invite_token": "once"})
    conn = db.connect()
    assert conn.execute("SELECT COALESCE(claimed,0) FROM invites WHERE token='once'").fetchone() == (0,)
    conn.close()


def test_url_routes_stay_reachable_when_enabled(client, add_invite):
    add_invite("tok", allow_url_uploads=1)
    r = client.post("/api/upload/url", json={"url": "", "invite_token": "tok"})
    assert r.status_code == 400
