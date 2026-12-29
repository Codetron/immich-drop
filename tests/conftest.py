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

import shutil

import httpx
import pytest
from fastapi.testclient import TestClient

from app import app as app_module
from app import db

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
    """Insert an invite row; keyword args override the columns."""
    def add(token="tok", **cols):
        row = {"token": token, "max_uses": -1, **cols}
        conn = db.connect()
        conn.execute(
            f"INSERT INTO invites ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})",
            list(row.values()),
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
