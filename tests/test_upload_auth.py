from datetime import datetime, timedelta

import pytest

from app import app as app_module
from conftest import JPEG, chunk_files, login

SID, IID = "abcd1234", "1234abcd"


def whole(client, token, sid=SID):
    data = {"item_id": IID, "session_id": sid, **({"invite_token": token} if token else {})}
    return client.post("/api/upload", data=data, files={"file": ("a.jpg", JPEG, "image/jpeg")})


def init(client, token, sid=SID):
    return client.post("/api/upload/chunk/init", json={"item_id": IID, "session_id": sid, "invite_token": token, "name": "a.jpg"})


def part(client, token, sid=SID):
    data = {"item_id": IID, "session_id": sid, "chunk_index": 0, "total_chunks": 1, **({"invite_token": token} if token else {})}
    return client.post("/api/upload/chunk", data=data, files={"chunk": ("p", JPEG)})


def complete(client, token, sid=SID):
    return client.post("/api/upload/chunk/complete", json={"item_id": IID, "session_id": sid, "invite_token": token, "name": "a.jpg"})


ROUTES = [whole, init, part, complete]


@pytest.mark.parametrize("route", ROUTES)
def test_anonymous_is_refused(client, immich, route):
    r = route(client, None)
    assert (r.status_code, r.json()) == (401, {"error": "unauthorized"})
    assert chunk_files() == [] and immich.writes == []


@pytest.mark.parametrize("route", ROUTES)
def test_public_page_allows_anonymous(client, settings, route):
    settings.public_upload_page_enabled = True
    assert route(client, None).status_code not in (401, 403)


@pytest.mark.parametrize("route", ROUTES)
def test_logged_in_session_is_allowed(client, route):
    login(client)
    assert route(client, None).status_code not in (401, 403)


@pytest.mark.parametrize("route", ROUTES)
def test_valid_invite_is_allowed(client, add_invite, route):
    add_invite("good")
    assert route(client, "good").status_code not in (401, 403)


def future():
    return (datetime.utcnow() + timedelta(days=1)).isoformat()


def past():
    return (datetime.utcnow() - timedelta(days=1)).isoformat()


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("cols, error", [
    (None, "invalid_invite"),
    ({"expires_at": past()}, "invite_expired"),
    ({"disabled": 1}, "invite_disabled"),
    ({"password_hash": app_module.hash_password("pw")}, "invite_password_required"),
    ({"max_uses": 2, "used_count": 2}, "invite_exhausted"),
])
def test_bad_invite_is_refused_before_any_work(client, immich, add_invite, route, cols, error):
    if cols is not None:
        add_invite("tok", **cols)
    r = route(client, "tok")
    assert (r.status_code, r.json()) == (403, {"error": error})
    assert chunk_files() == [] and immich.writes == []


@pytest.mark.parametrize("route", ROUTES)
def test_unlocked_password_invite_is_allowed(client, add_invite, route):
    add_invite("tok", password_hash=app_module.hash_password("pw"), expires_at=future())
    assert client.post("/api/invite/tok/auth", json={"password": "pw"}).status_code == 200
    assert route(client, "tok").status_code not in (401, 403)


@pytest.mark.parametrize("route", ROUTES)
def test_one_time_invite_claimed_by_another_session(client, immich, add_invite, route):
    add_invite("once", max_uses=1, claimed=1, claimed_by_session="other-session")
    r = route(client, "once")
    assert (r.status_code, r.json()) == (403, {"error": "invite_claimed"})
    assert chunk_files() == [] and immich.writes == []


def test_one_time_invite_stays_usable_by_its_claimer(client, add_invite):
    add_invite("once", max_uses=1, claimed=1, claimed_by_session=SID)
    assert whole(client, "once").status_code == 200
