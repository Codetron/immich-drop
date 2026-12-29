from datetime import datetime

import pytest

from app import db, invites
from conftest import login
from test_upload_auth import whole


@pytest.fixture
def invite(client, add_invite):
    add_invite("tok", owner_user_id="u1")
    login(client)
    return client


def expires():
    conn = db.connect()
    value = conn.execute("SELECT expires_at FROM invites").fetchone()[0]
    conn.close()
    return value


@pytest.mark.parametrize("given, stored", [
    ("2030-01-01T22:59:59.999Z", "2030-01-01T22:59:59"),
    ("2030-01-01T22:59:59+02:00", "2030-01-01T20:59:59"),
    ("2030-01-01T22:59:59.5", "2030-01-01T22:59:59"),
    ("2030-01-01", "2030-01-01T00:00:00"),
])
def test_expiry_is_stored_as_naive_utc(invite, given, stored):
    assert invite.patch("/api/invite/tok", json={"expiresAt": given}).status_code == 200
    assert expires() == stored


@pytest.mark.parametrize("given", ["garbage", "2030-13-45", 12])
def test_garbage_expiry_is_refused(invite, given):
    r = invite.patch("/api/invite/tok", json={"expiresAt": given})
    assert (r.status_code, r.json()) == (400, {"error": "invalid_expiry"})
    assert expires() is None


def test_null_clears_the_expiry(invite):
    invite.patch("/api/invite/tok", json={"expiresAt": "2030-01-01T00:00:00Z"})
    assert invite.patch("/api/invite/tok", json={"expiresAt": None}).status_code == 200
    assert expires() is None


def test_an_expired_invite_with_a_timezone_is_refused(invite, make_client):
    invite.patch("/api/invite/tok", json={"expiresAt": "2020-01-01T22:59:59.999Z"})
    r = whole(make_client(), "tok")
    assert (r.status_code, r.json()) == (403, {"error": "invite_expired"})


@pytest.mark.parametrize("stored, fixed", [
    ("2030-01-01T22:59:59+02:00", "2030-01-01T20:59:59"),
    ("2030-01-01T22:59:59Z", "2030-01-01T22:59:59"),
    ("2030-01-01T22:59:59", "2030-01-01T22:59:59"),
    ("garbage", "garbage"),
])
def test_init_db_rewrites_old_expiries_as_naive_utc(add_invite, stored, fixed):
    add_invite("tok", expires_at=stored)
    db.init_db()
    assert expires() == fixed


def test_an_unreadable_expiry_is_expired_everywhere(add_invite):
    add_invite("tok", expires_at="garbage", emails="a@example.com")
    assert invites.invite_status(-1, 0, "garbage", 0, 0, datetime.utcnow())[2:] == (False, "expired")
    assert invites.usable_emails() == set()
