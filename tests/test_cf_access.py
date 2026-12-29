import asyncio
import logging
from datetime import datetime, timedelta
from types import SimpleNamespace

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from app import app as app_module
from app import cf_access, invites, utils
from app.config import load_settings
from conftest import KEY, access_token


def who(token=None, header="Cf-Access-Jwt-Assertion", **headers):
    """The verified email for a request carrying this token."""
    request = SimpleNamespace(headers={**({header: token} if token else {}), **headers})
    return asyncio.run(cf_access.verified_email(request, app_module.SETTINGS))


def test_valid_token(cf):
    assert who(access_token()) == "guest@example.com"


def test_email_is_lowercased(cf):
    assert who(access_token("Guest@Example.COM")) == "guest@example.com"


@pytest.mark.parametrize("token", [
    access_token(aud=["other"]),
    access_token(iss="https://evil.example.com"),
    access_token(exp=1),
    access_token(exp=None),
    access_token(iat=None),
    access_token(iss=None),
    access_token(aud=None),
    access_token(email=None),
    access_token(email=""),
    access_token(email=7),
    access_token(key=rsa.generate_private_key(public_exponent=65537, key_size=2048)),
    access_token(key="k" * 40, algorithm="HS256"),
    access_token(key=None, algorithm="none"),
    "not-a-token",
], ids=lambda t: str(t)[:12])
def test_invalid_token(cf, token):
    assert who(token) is None


def test_a_refused_token_logs_a_warning_with_the_type_only(cf, caplog):
    token = access_token(email="private.person@example.com", exp=1)
    with caplog.at_level(logging.DEBUG):
        assert who(token) is None
    warnings = [r for r in caplog.records if r.name == "immich_drop.cf_access" and r.levelno == logging.WARNING]
    assert [r.getMessage() for r in warnings] == ["Access token refused (ExpiredSignatureError)"]
    assert token not in caplog.text and "private.person" not in caplog.text


def test_a_missing_token_logs_nothing(cf, caplog):
    with caplog.at_level(logging.DEBUG):
        assert who() is None
    assert [r for r in caplog.records if r.name.startswith("immich_drop")] == []


def test_missing_header_and_cookie_only(cf):
    assert who() is None
    assert who(Cookie=f"CF_Authorization={access_token()}") is None


def test_unknown_key_id_is_refused(cf):
    body = jwt.decode(access_token(), options={"verify_signature": False})
    assert who(jwt.encode(body, KEY, algorithm="RS256", headers={"kid": "other"})) is None


@pytest.mark.parametrize("value, expected", [
    (" B@Example.com, a@example.com;b@example.com\nc@example.com ", "a@example.com,b@example.com,c@example.com"),
    (["x@example.com", " X@example.com "], "x@example.com"),
])
def test_parse_emails(value, expected):
    assert utils.parse_emails(value) == expected


@pytest.mark.parametrize("value, error", [
    (None, "emails_required"), ("", "emails_required"), ([], "emails_required"),
    ("nope", "invalid_emails"), ("a@b", "invalid_emails"), ([1], "invalid_emails"), ({"a": 1}, "invalid_emails"),
])
def test_parse_emails_refuses(value, error):
    with pytest.raises(ValueError, match=error):
        utils.parse_emails(value)


def day(n):
    return (datetime.utcnow() + timedelta(days=n)).replace(microsecond=0).isoformat()


@pytest.mark.parametrize("cols, usable", [
    ({}, True),
    ({"expires_at": day(1)}, True),
    ({"expires_at": day(-1)}, False),
    ({"disabled": 1}, False),
    ({"max_uses": 2, "used_count": 1}, True),
    ({"max_uses": 2, "used_count": 2}, False),
    ({"max_uses": 1, "used_count": 1, "claimed": 1, "claimed_by_session": "s"}, True),
    ({"max_uses": 1, "used_count": 1, "claimed": 1, "expires_at": day(-1)}, False),
    ({"emails": ""}, False),
    ({"expires_at": "2099-01-01T00:00:00Z"}, False),
    ({"expires_at": "garbage"}, False),
])
def test_usable_emails(add_invite, cols, usable):
    add_invite("t", **{"emails": "a@example.com", **cols})
    assert invites.usable_emails() == ({"a@example.com"} if usable else set())


def sync():
    return asyncio.run(cf_access.sync_policy(app_module.app.state.httpx_client, app_module.SETTINGS))


def test_push_sends_the_complete_list(cf, add_invite):
    add_invite("a", emails="b@example.com,a@example.com")
    add_invite("b", emails="b@example.com,c@example.com")
    add_invite("off", emails="gone@example.com", disabled=1)
    assert sync() is True
    include = [{"email": {"email": e}} for e in ("a@example.com", "admin@example.com", "b@example.com", "c@example.com")]
    # Read-only fields and nulls are not sent; the other settings of the policy survive
    assert cf.puts == [{
        "name": "Guests", "decision": "allow", "session_duration": "12h", "include": include,
        "exclude": [{"email": {"email": "blocked@example.com"}}], "require": [{"geo": {"country_code": "IT"}}],
    }]
    assert [c.method for c in cf.calls] == ["GET", "PUT"]
    assert {c.headers["authorization"] for c in cf.calls} == {"Bearer secret-token"}
    assert all("/accounts/acct/access/policies/pol" in str(c.url) for c in cf.calls)


def test_one_unreadable_invite_does_not_stop_the_others(add_invite):
    add_invite("bad", emails="bad@example.com", expires_at="2099-01-01T00:00:00+02:00")
    add_invite("ok", emails="ok@example.com")
    assert invites.usable_emails() == {"ok@example.com"}


def test_database_failure_is_a_failed_sync(cf, monkeypatch):
    def broken():
        raise RuntimeError("db down")
    monkeypatch.setattr(invites, "usable_emails", broken)
    assert sync() is False
    assert cf.calls == []


def test_admins_stay_when_no_invite_is_usable(cf):
    assert sync() is True
    assert cf.emails == ["admin@example.com"]


def test_unchanged_list_is_not_pushed_again(cf, add_invite):
    add_invite("a", emails="a@example.com")
    sync()
    sync()
    assert len(cf.puts) == 1
    add_invite("b", emails="b@example.com")
    sync()
    assert len(cf.puts) == 2


def test_email_stays_while_another_usable_invite_has_it(cf, add_invite):
    add_invite("a", emails="shared@example.com")
    add_invite("b", emails="shared@example.com")
    sync()
    for token, left in (("a", True), ("b", False)):
        conn = app_module.db.connect()
        conn.execute("UPDATE invites SET disabled = 1 WHERE token = ?", (token,))
        conn.commit()
        conn.close()
        sync()
        assert ("shared@example.com" in cf.emails) is left


@pytest.mark.parametrize("fail", ["http", "success", "timeout"])
def test_failure_is_reported_and_retried(cf, add_invite, fail, caplog):
    add_invite("a", emails="a@example.com")
    cf.fail = fail
    with caplog.at_level(logging.DEBUG):
        assert sync() is False
    assert "secret-token" not in caplog.text
    cf.fail = None
    assert sync() is True
    assert "a@example.com" in cf.emails


def test_failed_put_is_pushed_again_even_if_it_may_have_applied(cf, add_invite):
    add_invite("a", emails="a@example.com")
    sync()
    add_invite("b", emails="b@example.com")
    cf.fail = "timeout"
    assert sync() is False
    conn = app_module.db.connect()
    conn.execute("DELETE FROM invites WHERE token = 'b'")
    conn.commit()
    conn.close()
    cf.fail = None
    assert sync() is True and len(cf.puts) == 2


def test_concurrent_changes_do_not_lose_an_email(cf, add_invite):
    async def slow(request):
        await asyncio.sleep(0.05)
        return cf(request)

    app_module.app.state.httpx_client = httpx.AsyncClient(transport=httpx.MockTransport(slow))

    async def create(token, delay):
        await asyncio.sleep(delay)
        add_invite(token, emails=f"{token}@example.com")
        await cf_access.sync_policy(app_module.app.state.httpx_client, app_module.SETTINGS)

    async def both():
        await asyncio.gather(create("a", 0), create("b", 0.02))

    asyncio.run(both())
    assert cf.emails == ["a@example.com", "admin@example.com", "b@example.com"]


CF_VARS = ["CF_ACCESS_TEAM_DOMAIN", "CF_ACCESS_AUD", "CF_ACCOUNT_ID", "CF_ACCESS_POLICY_ID", "CF_API_TOKEN", "CF_ACCESS_ADMIN_EMAILS"]


def test_settings_off_by_default(monkeypatch):
    for v in CF_VARS:
        monkeypatch.delenv(v, raising=False)
    assert load_settings().access_invites_enabled is False


def test_settings_all_set(monkeypatch):
    for v in CF_VARS:
        monkeypatch.setenv(v, "x")
    assert load_settings().access_invites_enabled is True


@pytest.mark.parametrize("missing", [CF_VARS[:1], CF_VARS[1:3], CF_VARS[-1:]])
def test_partial_settings_fail_at_startup(monkeypatch, missing):
    for v in CF_VARS:
        monkeypatch.setenv(v, "x")
    for v in missing:
        monkeypatch.delenv(v)
    with pytest.raises(ValueError) as e:
        load_settings()
    assert all(v in str(e.value) for v in missing)
    assert not any(v in str(e.value) for v in CF_VARS if v not in missing)
