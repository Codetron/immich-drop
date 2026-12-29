import base64
import hashlib
import os

import pytest

from app import app as app_module
from app.utils import _BLOCK as BLOCK
from conftest import JPEG, asset_payload, chunk_files, login

SID, IID = "abcd1234", "1234abcd"
MIB = 1024 * 1024
DATA = JPEG + os.urandom(3 * MIB)


def post_whole(client, data=DATA):
    return client.post("/api/upload", data={"item_id": IID, "session_id": SID}, files={"file": ("a.jpg", data, "image/jpeg")})


def init(client, size=None):
    return client.post("/api/upload/chunk/init", json={"item_id": IID, "session_id": SID, "name": "a.jpg", "size": size})


def post_part(client, index, total, data):
    return client.post(
        "/api/upload/chunk",
        data={"item_id": IID, "session_id": SID, "chunk_index": index, "total_chunks": total},
        files={"chunk": ("p", data)},
    )


def complete(client):
    return client.post("/api/upload/chunk/complete", json={"item_id": IID, "session_id": SID, "name": "a.jpg"})


def split(data, n):
    step = -(-len(data) // n)
    return [data[i:i + step] for i in range(0, len(data), step)]


@pytest.fixture
def user(client, immich):
    login(client)
    immich.requests.clear()
    return client


class ReadSpy:
    """A file that records how much each read asked for (-1 or None: everything at once)."""

    def __init__(self, file, sizes):
        self._file, self._sizes = file, sizes

    def read(self, size=-1):
        self._sizes.append(float("inf") if size is None or size < 0 else size)
        return self._file.read(size)

    def __getattr__(self, name):
        return getattr(self._file, name)


@pytest.fixture
def reads(monkeypatch):
    """The size of every read of the uploaded file on its way to Immich."""
    sizes = []
    real = app_module.process_upload

    async def spying(request, file, **kwargs):
        return await real(request, file=ReadSpy(file, sizes), **kwargs)

    monkeypatch.setattr(app_module, "process_upload", spying)
    return sizes


def test_a_whole_upload_is_never_read_at_once(user, reads):
    assert post_whole(user).status_code == 200
    assert reads and max(reads) <= BLOCK


def test_a_chunked_upload_is_never_read_at_once(user, reads):
    parts = split(DATA, 3)
    init(user, len(DATA))
    for i, p in enumerate(parts):
        post_part(user, i, len(parts), p)
    assert complete(user).status_code == 200
    assert reads and max(reads) <= BLOCK


def test_whole_file_reaches_immich_intact(user, immich):
    assert post_whole(user).status_code == 200
    (req,) = immich.assets
    assert asset_payload(req) == DATA
    assert req.headers["x-immich-checksum"] == hashlib.sha1(DATA).hexdigest()
    assert int(req.headers["content-length"]) == len(req.content)


def test_chunked_round_trip_is_identical_and_cleaned_up(user, immich):
    parts = split(DATA, 3)
    assert init(user, len(DATA)).status_code == 200
    for i, p in enumerate(parts):
        assert post_part(user, i, len(parts), p).status_code == 200
    assert complete(user).status_code == 200
    (req,) = immich.assets
    assert asset_payload(req) == DATA
    assert req.headers["x-immich-checksum"] == hashlib.sha1(DATA).hexdigest()
    assert chunk_files() == []


def test_missing_part_keeps_the_parts_so_the_client_can_retry(user, immich):
    parts = split(DATA, 3)
    init(user)
    post_part(user, 0, 3, parts[0])
    post_part(user, 2, 3, parts[2])
    r = complete(user)
    assert (r.status_code, r.json()["error"], r.json()["index"]) == (400, "missing_part", 1)
    assert len(chunk_files()) == 3  # two parts + meta.json
    assert immich.assets == []
    post_part(user, 1, 3, parts[1])
    assert complete(user).status_code == 200
    assert asset_payload(immich.assets[0]) == DATA


@pytest.mark.parametrize("index", [-1, 3])
def test_chunk_index_must_be_in_range(user, index):
    r = post_part(user, index, 3, b"x")
    assert (r.status_code, r.json()) == (400, {"error": "invalid_chunk"})
    assert chunk_files() == []


@pytest.fixture
def limit(settings):
    settings.max_upload_size_mb = 1


def test_no_limit_by_default(user):
    assert post_whole(user).status_code == 200


def test_limit_on_whole_files(user, immich, limit):
    r = post_whole(user)
    assert (r.status_code, r.json()) == (413, {"error": "file_too_large"})
    assert immich.assets == [] and immich.requests == []
    assert post_whole(user, JPEG).status_code == 200


def test_limit_at_chunk_init_from_declared_size(user, limit):
    r = init(user, 2 * MIB)
    assert (r.status_code, r.json()) == (413, {"error": "file_too_large"})
    assert chunk_files() == []
    assert init(user, 10).status_code == 200


def test_limit_on_the_real_total_while_parts_arrive(user, immich, limit):
    assert init(user, 10).status_code == 200  # a lying client
    assert post_part(user, 0, 3, JPEG + b"\0" * (600 * 1024)).status_code == 200
    r = post_part(user, 1, 3, b"\0" * (600 * 1024))
    assert (r.status_code, r.json()) == (413, {"error": "file_too_large"})
    assert chunk_files() == []


def test_re_sent_part_does_not_count_twice(user, limit):
    part = JPEG + b"\0" * (600 * 1024)
    assert post_part(user, 0, 2, part).status_code == 200
    assert post_part(user, 0, 2, part).status_code == 200


def test_limit_on_the_extension_api(client, immich, limit):
    big = JPEG + b"\0" * (2 * MIB)
    r = client.post("/api/upload/file", files={"file": ("a.jpg", big, "image/jpeg")})
    assert (r.status_code, r.json()) == (413, {"error": "file_too_large"})
    r = client.post("/api/upload/base64", json={"data": base64.b64encode(big).decode(), "filename": "a.jpg"})
    assert (r.status_code, r.json()) == (413, {"error": "file_too_large"})
    r = client.post("/api/upload/batch", files=[("files", ("a.jpg", big, "image/jpeg")), ("files", ("b.jpg", JPEG, "image/jpeg"))])
    assert r.status_code == 200
    assert [x["status"] for x in r.json()["results"]] == ["error", "success"]
    assert r.json()["results"][0]["error"] == "file_too_large"
    assert len(immich.assets) == 1


def test_extension_api_forwards_files_intact(client, immich):
    r = client.post("/api/upload/file", files={"file": ("a.jpg", DATA, "image/jpeg")})
    assert r.status_code == 200 and r.json()["status"] == "success"
    assert asset_payload(immich.assets[0]) == DATA
    assert immich.assets[0].headers["x-immich-checksum"] == hashlib.sha1(DATA).hexdigest()
    r = client.post("/api/upload/base64", json={"data": base64.b64encode(DATA).decode(), "filename": "b.jpg"})
    assert r.status_code == 200
    assert asset_payload(immich.assets[1]) == DATA
