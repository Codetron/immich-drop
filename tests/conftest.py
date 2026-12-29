"""Fixtures: the app runs on a temp state dir against a fake Immich (no network)."""
import os
import tempfile

_TMP = tempfile.mkdtemp()
os.environ.update(
    STATE_DB=os.path.join(_TMP, "state.db"),
    CHUNK_DIR=os.path.join(_TMP, "chunks"),
    IMMICH_BASE_URL="http://immich.test/api",
    IMMICH_API_KEY="server-key",
    CHUNKED_UPLOADS_ENABLED="true",
    SESSION_SECRET="test-secret",
)

import asyncio
import json
import shutil
import time

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from app import app as app_module
from app import cf_access, db

JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 1000


class FakeImmich:
    """Records the calls the app makes to Immich and answers like a minimal server."""

    def __init__(self):
        self.requests = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if path == "/api/assets":
            return httpx.Response(201, json={"id": "asset-1", "status": "created"})
        if path == "/api/assets/bulk-upload-check":
            return httpx.Response(200, json={"results": []})
        if path == "/api/users/me":
            return httpx.Response(200, json={"email": "a@b.c", "id": "u1", "isAdmin": True})
        if path == "/api/albums":
            return httpx.Response(200, json=[{"id": "al1", "albumName": "Trip"}])
        return httpx.Response(404, json={"message": "not found"})

    @property
    def assets(self):
        """Uploads that reached /assets."""
        return [r for r in self.requests if r.url.path == "/api/assets"]

    @property
    def writes(self):
        """Calls that hash-check or store a file (everything but share-key lookups)."""
        return [r for r in self.requests if "shared-links" not in r.url.path]


@pytest.fixture
def immich():
    return FakeImmich()


@pytest.fixture
def make_client(immich):
    """Factory for clients with their own cookie jar (one per browser session)."""
    app_module.app.state.httpx_client = httpx.AsyncClient(transport=httpx.MockTransport(immich))
    return lambda: TestClient(app_module.app)


@pytest.fixture
def client(make_client):
    return make_client()


@pytest.fixture(autouse=True)
def clean_state():
    """Reset invites, uploads and staged chunks, and restore settings after each test."""
    saved = dict(vars(app_module.SETTINGS))
    yield
    vars(app_module.SETTINGS).update(saved)
    conn = db.connect()
    for table in ("invites", "uploads"):
        conn.execute(f"DELETE FROM {table}")
    conn.commit()
    conn.close()
    shutil.rmtree(app_module.CHUNK_ROOT, ignore_errors=True)
    os.makedirs(app_module.CHUNK_ROOT)


@pytest.fixture
def settings():
    return app_module.SETTINGS


@pytest.fixture
def add_invite():
    """Insert an invite row; keyword args override the columns.

    `emails` ("a@example.com,b@example.com") and `email_info` (JSON {address: {lang, sent}}, as the first
    versions stored it) become rows of invite_guests.
    """
    def add(token="tok", **cols):
        emails = cols.pop("emails", None) or ""
        info = json.loads(cols.pop("email_info", None) or "{}")
        row = {"token": token, "max_uses": -1, **cols}
        conn = db.connect()
        conn.execute(
            f"INSERT INTO invites ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})",
            list(row.values()),
        )
        for email in filter(None, emails.split(",")):
            entry = info.get(email, {})
            conn.execute(
                "INSERT INTO invite_guests (invite_token, email, lang, sent) VALUES (?,?,?,?)",
                (token, email, entry.get("lang"), 1 if entry.get("sent") else 0),
            )
        conn.commit()
        conn.close()
        return token
    return add


def login(client):
    """Log the client in with an Immich API key."""
    assert client.post("/api/login", json={"password": "user-key"}).status_code == 200


def chunk_files():
    """Everything staged under the chunk dir."""
    return [os.path.join(d, f) for d, _, fs in os.walk(app_module.CHUNK_ROOT) for f in fs]


def asset_payload(request: httpx.Request) -> bytes:
    """The file bytes inside the multipart body sent to Immich."""
    boundary = request.headers["content-type"].split("boundary=")[1].encode()
    body = request.content
    start = body.index(b'name="assetData"')
    start = body.index(b"\r\n\r\n", start) + 4
    return body[start:body.rindex(b"\r\n--" + boundary + b"--")]


TEAM, AUD = "team.example.com", "aud-1"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
JWKS = {"keys": [{**jwt.algorithms.RSAAlgorithm.to_jwk(KEY.public_key(), as_dict=True), "kid": "k1", "alg": "RS256", "use": "sig"}]}


def access_token(email="guest@example.com", key=KEY, algorithm="RS256", **claims):
    """A Cloudflare Access style token signed with the test key; claims override or (None) drop the defaults."""
    now = int(time.time())
    body = {"iss": f"https://{TEAM}", "aud": [AUD], "iat": now, "exp": now + 300, "email": email, **claims}
    return jwt.encode({k: v for k, v in body.items() if v is not None}, key, algorithm=algorithm, headers={"kid": "k1"})


def as_guest(client, email="guest@example.com", **claims):
    """Send the Access header on every request of this client."""
    client.headers["Cf-Access-Jwt-Assertion"] = access_token(email, **claims)


class FakeCloudflare:
    """The Access policy API: a stored reusable policy, the calls it got, and optional failures."""

    def __init__(self):
        self.calls = []
        self.fail = None
        self.policy = {
            "id": "pol", "name": "Guests", "decision": "allow", "session_duration": "12h",
            "created_at": "2026-01-01T00:00:00Z", "updated_at": "2026-01-02T00:00:00Z",
            "account_id": "acct", "app_count": 1, "reusable": True,
            "approval_required": None,
            "include": [{"email": {"email": "old@example.com"}}],
            "exclude": [{"email": {"email": "blocked@example.com"}}],
            "require": [{"geo": {"country_code": "IT"}}],
        }

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        if self.fail == "timeout":
            raise httpx.ReadTimeout("timeout")
        if self.fail in ("http", "refused", "rate"):
            status = {"http": 500, "refused": 403, "rate": 429}[self.fail]
            return httpx.Response(status, json={"success": False, "errors": [{"message": "private detail"}]})
        if self.fail == "success":
            return httpx.Response(200, json={"success": False, "errors": [{"code": 1}]})
        if request.method == "PUT":
            self.policy = json.loads(request.content)
        return httpx.Response(200, json={"success": True, "result": self.policy})

    @property
    def puts(self):
        return [json.loads(r.content) for r in self.calls if r.method == "PUT"]

    @property
    def emails(self):
        """The list the policy holds now."""
        return [i["email"]["email"] for i in self.policy["include"]]


@pytest.fixture
def cf(make_client, immich, settings, monkeypatch):
    """Access invites switched on, with the keys and the policy API served locally."""
    vars(settings).update(
        cf_access_team_domain=TEAM, cf_access_aud=AUD, cf_account_id="acct",
        cf_access_policy_id="pol", cf_api_token="secret-token", cf_access_admin_emails="Admin@example.com",
    )
    monkeypatch.setattr(jwt.PyJWKClient, "fetch_data", lambda self: JWKS)
    monkeypatch.setattr(cf_access, "_last", None)
    monkeypatch.setattr(cf_access, "_failure", "access_sync_failed")
    monkeypatch.setattr(cf_access, "_lock", asyncio.Lock())
    cf_access._jwks.cache_clear()
    fake = FakeCloudflare()
    app_module.app.state.httpx_client = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: (fake if r.url.host == "api.cloudflare.com" else immich)(r))
    )
    return fake
