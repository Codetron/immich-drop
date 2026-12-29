import asyncio
import base64
import logging
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from app import app as app_module
from app import cf_access, db
from conftest import JPEG, access_token, as_guest, chunk_files, login
from test_upload_auth import complete, init, part, whole

ACCESS_ERRORS = {"access_required", "access_email_mismatch"}
EMAIL = "guest@example.com"
IMAGE = ("a.jpg", JPEG, "image/jpeg")


def info(c, t):
    return c.get(f"/api/invite/{t}")


def auth(c, t):
    return c.post(f"/api/invite/{t}/auth", json={})


def url(c, t):
    return c.post("/api/upload/url", json={"url": "", "invite_token": t})


def urls(c, t):
    return c.post("/api/upload/urls", json={"urls": [""], "invite_token": t})


def batch(c, t):
    return c.post("/api/upload/batch", data={"invite_token": t}, files=[("files", IMAGE)])


def file(c, t):
    return c.post("/api/upload/file", data={"invite_token": t}, files={"file": IMAGE})


def base64_upload(c, t):
    return c.post("/api/upload/base64", json={"data": base64.b64encode(JPEG).decode(), "invite_token": t})


ROUTES = [info, auth, whole, init, part, complete, url, urls, batch, file, base64_upload]


@pytest.fixture
def share(monkeypatch):
    """The key "share-key" is an Immich shared link that allows uploads."""
    async def fetch(request, key):
        data = {"albumId": "al1", "albumName": "Trip", "type": "ALBUM", "allowUpload": True, "expiresAt": None}
        return (data, 200) if key == "share-key" else (None, 404)
    monkeypatch.setattr(app_module, "fetch_immich_share", fetch)


def error_of(r):
    return r.json().get("error") if r.headers["content-type"].startswith("application/json") else None


@pytest.mark.parametrize("route", ROUTES)
def test_no_identity(cf, client, add_invite, route):
    add_invite("tok", emails=EMAIL)
    r = route(client, "tok")
    assert (r.status_code, r.json()) == (401, {"error": "access_required"})


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("claims", [{"email": "other@example.com"}, {"email": EMAIL, "aud": ["x"]}], ids=["other", "forged"])
def test_other_identity(cf, client, add_invite, route, claims):
    add_invite("tok", emails=EMAIL)
    as_guest(client, **claims)
    r = route(client, "tok")
    expected = {"error": "access_email_mismatch"} if claims["email"] != EMAIL else {"error": "access_required"}
    assert (r.status_code, r.json()) == (403 if claims["email"] != EMAIL else 401, expected)


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("invite_emails, guest", [
    (EMAIL, EMAIL),
    (EMAIL, "GUEST@Example.COM"),
    ("a@example.com,guest@example.com", EMAIL),
])
def test_right_identity(cf, client, add_invite, route, invite_emails, guest):
    add_invite("tok", emails=invite_emails, allow_url_uploads=1)
    as_guest(client, guest)
    r = route(client, "tok")
    assert r.status_code != 401 and error_of(r) not in ACCESS_ERRORS


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("cols", [{}, {"emails": ""}], ids=["null", "empty"])
def test_invite_without_emails_is_refused(cf, client, add_invite, route, cols):
    add_invite("tok", **cols)
    as_guest(client)
    r = route(client, "tok")
    assert (r.status_code, r.json()) == (403, {"error": "access_email_mismatch"})


@pytest.mark.parametrize("route", ROUTES)
def test_shared_link_key_needs_an_identity(cf, client, share, route):
    r = route(client, "share-key")
    assert (r.status_code, r.json()) == (401, {"error": "access_required"})
    as_guest(client, "anyone@example.com")
    r = route(client, "share-key")
    assert r.status_code != 401 and error_of(r) not in ACCESS_ERRORS


@pytest.mark.parametrize("route", ROUTES)
def test_refusal_comes_before_password_claim_and_use(cf, client, immich, add_invite, route):
    add_invite("tok", emails=EMAIL, max_uses=1, allow_url_uploads=1, password_hash=app_module.hash_password("pw"))
    for headers in ({}, {"Cf-Access-Jwt-Assertion": access_token("other@example.com")}):
        r = route(client, "tok") if not headers else (client.headers.update(headers), route(client, "tok"))[1]
        assert error_of(r) in ACCESS_ERRORS
    conn = db.connect()
    assert conn.execute("SELECT used_count, claimed, claimed_by_session FROM invites").fetchone() == (0, 0, None)
    conn.close()
    assert chunk_files() == [] and immich.writes == []
    assert "inviteAuth" not in client.cookies.get("session", "")


@pytest.mark.parametrize("route", ROUTES)
def test_refusal_does_not_use_up_a_counted_invite(cf, client, add_invite, route):
    add_invite("tok", emails=EMAIL, max_uses=3, allow_url_uploads=1)
    as_guest(client, "other@example.com")
    route(client, "tok")
    conn = db.connect()
    assert conn.execute("SELECT used_count FROM invites").fetchone() == (0,)
    conn.close()


def test_cookie_and_junk_header_are_not_identities(cf, client, add_invite):
    add_invite("tok", emails=EMAIL)
    client.cookies.set("CF_Authorization", access_token())
    assert info(client, "tok").status_code == 401
    client.headers["Cf-Access-Jwt-Assertion"] = "junk"
    assert info(client, "tok").status_code == 401


def test_claimed_one_time_invite_is_still_guarded(cf, client, add_invite):
    add_invite("once", emails=EMAIL, max_uses=1, claimed=1, claimed_by_session="abcd1234")
    as_guest(client, "other@example.com")
    assert whole(client, "once").json() == {"error": "access_email_mismatch"}
    as_guest(client)
    assert whole(client, "once").status_code == 200


@pytest.mark.parametrize("route", [whole, init, url, urls, batch, file, base64_upload])
@pytest.mark.parametrize("public_page", [False, True])
def test_access_on_refuses_anonymous_uploads(cf, client, settings, route, public_page):
    settings.public_upload_page_enabled = public_page
    assert route(client, None).status_code == 401


@pytest.mark.parametrize("route", [whole, url, urls, batch, file, base64_upload])
def test_access_off_leaves_anonymous_uploads_as_they_were(client, settings, route):
    settings.public_upload_page_enabled = True
    assert route(client, None).status_code != 401


def test_admin_session_without_a_token_keeps_working(cf, client):
    login(client)
    assert whole(client, None).status_code == 200


def test_public_page_does_not_open_uploads_with_access_on(cf, client, settings):
    assert whole(client, None).status_code == 401
    settings.public_upload_page_enabled = True
    assert whole(client, None).status_code == 401


def test_upload_event_records_the_verified_email(cf, make_client, add_invite):
    add_invite("tok", emails=EMAIL, owner_user_id="u1")
    guest, admin = make_client(), make_client()
    as_guest(guest, "GUEST@example.com")
    assert whole(guest, "tok").status_code == 200
    login(admin)
    assert admin.get("/api/invite/tok/uploads").json()["items"][0]["accessEmail"] == EMAIL


@pytest.mark.parametrize("route", ROUTES)
def test_feature_off_ignores_the_header_and_the_email_list(client, add_invite, route, monkeypatch):
    async def boom(*a):
        raise AssertionError("Cloudflare must not be called")
    monkeypatch.setattr(cf_access, "sync_policy", boom)
    add_invite("tok", allow_url_uploads=1)
    client.headers["Cf-Access-Jwt-Assertion"] = "junk"
    r = route(client, "tok")
    assert r.status_code != 401 and error_of(r) not in ACCESS_ERRORS


def test_feature_off_creates_without_emails(client, monkeypatch):
    async def boom(*a):
        raise AssertionError("Cloudflare must not be called")
    monkeypatch.setattr(cf_access, "sync_policy", boom)
    login(client)
    assert not app_module.SETTINGS.access_invites_enabled
    assert client.get("/api/config").json()["access_invites_enabled"] is False
    r = client.post("/api/invites", json={"emails": ["x@example.com"]})
    assert r.status_code == 200 and "accessSynced" not in r.json()
    assert client.get("/api/invites").json()["items"][0]["emails"] == []
    token = r.json()["token"]
    assert "accessSynced" not in client.post("/api/invites/bulk", json={"tokens": [token]}).json()


@pytest.fixture
def admin(cf, client):
    login(client)
    return client


def create(admin, **body):
    return admin.post("/api/invites", json={"maxUses": -1, **body})


def stored(column="emails"):
    conn = db.connect()
    if column == "emails":
        rows = conn.execute(
            "SELECT (SELECT group_concat(email) FROM (SELECT email FROM invite_guests WHERE invite_token = i.token ORDER BY email)) FROM invites i"
        ).fetchall()
    else:
        rows = conn.execute(f"SELECT {column} FROM invites").fetchall()
    conn.close()
    return [r[0] for r in rows]


def test_config_flag(cf, client):
    assert client.get("/api/config").json()["access_invites_enabled"] is True


def test_create_stores_emails_and_pushes_them(admin, cf):
    r = create(admin, emails=" B@example.com, a@example.com ")
    assert r.status_code == 200
    assert stored() == ["a@example.com,b@example.com"]
    assert cf.emails == ["a@example.com", "admin@example.com", "b@example.com"]
    assert admin.get("/api/invites").json()["items"][0]["emails"] == ["a@example.com", "b@example.com"]


@pytest.mark.parametrize("body, error", [
    ({}, "emails_required"), ({"emails": ""}, "emails_required"), ({"emails": []}, "emails_required"),
    ({"emails": "not-an-email"}, "invalid_emails"), ({"emails": ["ok@example.com", "bad"]}, "invalid_emails"),
])
def test_create_needs_valid_emails(admin, cf, body, error):
    r = create(admin, **body)
    assert (r.status_code, r.json()) == (400, {"error": error})
    assert stored() == [] and cf.calls == []


@pytest.mark.parametrize("fail", ["http", "success", "timeout"])
def test_create_is_all_or_nothing(admin, cf, fail, caplog):
    cf.fail = fail
    with caplog.at_level(logging.DEBUG):
        r = create(admin, emails=EMAIL)
    assert (r.status_code, r.json()) == (502, {"error": "access_sync_failed", "rejected": ["guest@example.com"]})
    assert stored() == []
    assert "secret-token" not in r.text + caplog.text
    cf.fail = None
    assert create(admin, emails=EMAIL).status_code == 200
    assert EMAIL in cf.emails


@pytest.mark.parametrize("fail, key", [
    ("timeout", "access_sync_failed"), ("http", "access_sync_failed"), ("rate", "access_sync_failed"), ("refused", "access_sync_refused"),
])
def test_the_two_reasons_have_two_keys_and_no_cloudflare_text(admin, cf, fail, key):
    cf.fail = fail
    r = create(admin, emails=EMAIL)
    assert (r.status_code, r.json()["error"]) == (502, key)
    assert "private detail" not in r.text


def test_failed_create_leaves_no_email_behind(admin, cf):
    cf.fail = "timeout"
    create(admin, emails="late@example.com")
    cf.fail = None
    asyncio.run(app_module.sync_access())
    assert cf.emails == ["admin@example.com"]


def test_patch_changes_but_never_empties_the_emails(admin, cf):
    token = create(admin, emails="a@example.com").json()["token"]
    r = admin.patch(f"/api/invite/{token}", json={"emails": "b@example.com"})
    assert (r.status_code, r.json()["accessSynced"]) == (200, True)
    assert stored() == ["b@example.com"] and cf.emails == ["admin@example.com", "b@example.com"]
    for value in ("", [], "bad"):
        assert admin.patch(f"/api/invite/{token}", json={"emails": value}).status_code == 400
    assert stored() == ["b@example.com"]


def test_patch_unknown_invite_is_404_and_pushes_nothing(admin, cf):
    assert admin.patch("/api/invite/nope", json={"emails": EMAIL}).status_code == 404
    assert cf.calls == []


def test_patch_keeps_the_change_when_cloudflare_fails(admin, cf):
    token = create(admin, emails=EMAIL).json()["token"]
    cf.fail = "http"
    r = admin.patch(f"/api/invite/{token}", json={"disabled": True})
    assert (r.status_code, r.json()["accessSynced"]) == (200, False)
    assert stored("disabled") == [1] and EMAIL in cf.emails
    cf.fail = None
    asyncio.run(app_module.sync_access())
    assert cf.emails == ["admin@example.com"]


def test_patch_that_adds_an_address_cloudflare_refuses_does_not_keep_it(admin, cf):
    token = create(admin, emails=[{"email": "a@example.com", "lang": "it"}, "b@example.com"]).json()["token"]
    admin.post(f"/api/invite/{token}/email", json={"emails": ["a@example.com"]})
    cf.fail = "refused"
    r = admin.patch(f"/api/invite/{token}", json={"name": "Kept", "emails": [{"email": "a@example.com"}, "new@example.com"]})
    assert (r.status_code, r.json()) == (502, {"error": "access_sync_refused", "rejected": ["new@example.com"]})
    # The address that was added is gone, the removed one stays removed, the known one keeps language and state, the rest is saved
    assert stored() == ["a@example.com"] and stored("name") == ["Kept"]
    guest = admin.get("/api/invites").json()["items"][0]["guests"]
    assert guest == [{"email": "a@example.com", "lang": "it", "sent": False}]
    cf.fail = None
    asyncio.run(app_module.sync_access())
    assert cf.emails == ["a@example.com", "admin@example.com"]


def test_patch_without_new_addresses_stays_200_when_cloudflare_fails(admin, cf):
    token = create(admin, emails="a@example.com,b@example.com").json()["token"]
    cf.fail = "http"
    r = admin.patch(f"/api/invite/{token}", json={"emails": "a@example.com"})
    assert (r.status_code, r.json()["accessSynced"]) == (200, False)
    assert stored() == ["a@example.com"]


@pytest.mark.parametrize("call", [
    lambda c, t: c.patch(f"/api/invite/{t}", json={"disabled": True}),
    lambda c, t: c.post("/api/invites/bulk", json={"tokens": [t], "action": "disable"}),
    lambda c, t: c.post("/api/invites/delete", json={"tokens": [t]}),
], ids=["patch", "bulk", "delete"])
def test_disable_and_delete_remove_the_email(admin, cf, call):
    token = create(admin, emails=EMAIL).json()["token"]
    other = create(admin, emails="keep@example.com").json()["token"]
    assert call(admin, token).json()["accessSynced"] is True
    assert cf.emails == ["admin@example.com", "keep@example.com"] and other


def test_bulk_enable_brings_the_email_back(admin, cf):
    token = create(admin, emails=EMAIL).json()["token"]
    admin.post("/api/invites/bulk", json={"tokens": [token], "action": "disable"})
    assert EMAIL not in cf.emails
    admin.post("/api/invites/bulk", json={"tokens": [token], "action": "enable"})
    assert EMAIL in cf.emails


@pytest.mark.parametrize("call", [
    lambda c, t: c.post("/api/invites/bulk", json={"tokens": [t], "action": "disable"}),
    lambda c, t: c.post("/api/invites/delete", json={"tokens": [t]}),
], ids=["bulk", "delete"])
def test_bulk_changes_report_a_failed_sync(admin, cf, call):
    token = create(admin, emails=EMAIL).json()["token"]
    cf.fail = "success"
    assert call(admin, token).json()["accessSynced"] is False


def test_email_stays_while_another_invite_has_it(admin, cf):
    first = create(admin, emails=EMAIL).json()["token"]
    create(admin, emails=EMAIL)
    admin.post("/api/invites/delete", json={"tokens": [first]})
    assert EMAIL in cf.emails


def test_exhausted_and_expired_invites_leave_the_policy_on_the_next_sync(admin, cf, add_invite):
    add_invite("used", emails="used@example.com", max_uses=1, used_count=1)
    add_invite("full", emails="full@example.com", max_uses=1, used_count=0)
    add_invite("gone", emails="gone@example.com", expires_at="2000-01-01T00:00:00")
    asyncio.run(app_module.sync_access())
    assert cf.emails == ["admin@example.com", "full@example.com", "used@example.com"]
    conn = db.connect()
    conn.execute("UPDATE invites SET max_uses = 5, used_count = 5 WHERE token IN ('used', 'full')")
    conn.commit()
    conn.close()
    asyncio.run(app_module.sync_access())
    assert cf.emails == ["admin@example.com"]


def test_cleanup_loop_retries_after_a_failure(cf, add_invite, monkeypatch):
    real_sleep = asyncio.sleep
    mock = httpx.AsyncClient(transport=httpx.MockTransport(cf))
    monkeypatch.setattr(app_module.httpx, "AsyncClient", lambda **kw: mock)
    monkeypatch.setattr(asyncio, "sleep", lambda s: real_sleep(0.01))
    add_invite("a", emails="a@example.com")
    cf.fail = "http"
    with TestClient(app_module.app):
        time.sleep(0.2)
        assert "a@example.com" not in cf.emails
        cf.fail = None
        time.sleep(0.3)
    assert "a@example.com" in cf.emails
    assert len(cf.puts) == 1


def test_concurrent_creates_keep_every_email(admin, cf, make_client):
    # The first Cloudflare call is slow, so the second create lands while the first push is in
    # flight; unserialised, the first (older) list would be written last and drop the emails
    delays = iter([0.1] + [0.0] * 20)

    async def slow_cf(request):
        await asyncio.sleep(next(delays))
        return cf(request)

    clients = [make_client() for _ in range(3)]
    for c in clients:
        login(c)

    async def run():
        transport = httpx.MockTransport(slow_cf)
        app_module.app.state.httpx_client = httpx.AsyncClient(transport=transport)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app_module.app), base_url="http://testserver") as api:
            await asyncio.gather(*[
                api.post("/api/invites", json={"maxUses": -1, "emails": f"g{i}@example.com"}, cookies=c.cookies)
                for i, c in enumerate(clients)
            ])
    asyncio.run(run())
    assert cf.emails == ["admin@example.com", "g0@example.com", "g1@example.com", "g2@example.com"]


def test_token_is_not_in_responses_or_logs(admin, cf, caplog):
    with caplog.at_level(logging.DEBUG):
        cf.fail = "http"
        texts = [create(admin, emails=EMAIL).text, admin.get("/api/config").text, admin.get("/api/invites").text]
    assert "secret-token" not in " ".join(texts) + caplog.text
