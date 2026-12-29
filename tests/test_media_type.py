import base64

import pytest

from app.utils import detect_file_type, is_media
from conftest import JPEG, asset_payload, login

PAD = b"\x00" * 600
RIFF = b"RIFF\x00\x00\x00\x00"
ISO = b"\x00\x00\x00\x00"
TS = b"G" + b"\x00" * 187 + b"G" + b"\x00" * 100
FTYP = lambda brand: b"\x00\x00\x00\x18ftyp" + brand + b"\x00\x00\x00\x00"  # noqa: E731

ACCEPTED = {
    "jpeg": b"\xff\xd8\xff\xe0",
    "png": b"\x89PNG\r\n\x1a\n",
    "gif87a": b"GIF87a",
    "gif89a": b"GIF89a",
    "webp": RIFF + b"WEBPVP8 ",
    "bmp": b"BM" + b"\x00" * 12,
    "tiff little endian": b"II*\x00",
    "tiff big endian": b"MM\x00*",
    "cr2": b"II*\x00\x10\x00\x00\x00CR\x02\x00",
    "heic": FTYP(b"heic"),
    "heif": FTYP(b"mif1"),
    "avif": FTYP(b"avif"),
    "cr3": FTYP(b"crx "),
    "raf": b"FUJIFILMCCD-RAW 0201",
    "rw2": b"IIU\x00\x18\x00\x00\x00",
    "orf little endian": b"IIRO\x08\x00\x00\x00",
    "orf big endian": b"MMOR\x00\x00\x00\x08",
    "orf iirs": b"IIRS\x08\x00\x00\x00",
    "jxl codestream": b"\xff\x0a\x00\x00",
    "jxl container": b"\x00\x00\x00\x0cJXL \r\n\x87\n",
    "jp2": b"\x00\x00\x00\x0cjP  \r\n\x87\n",
    "mp4": FTYP(b"isom"),
    "mov": FTYP(b"qt  "),
    "m4v": FTYP(b"M4V "),
    "3gp": FTYP(b"3gp4"),
    "quicktime moov": ISO + b"moov",
    "quicktime mdat": ISO + b"mdat",
    "quicktime wide": ISO + b"wide",
    "quicktime free": ISO + b"free",
    "quicktime skip": ISO + b"skip",
    "quicktime large mdat": b"\x01\x02\x03\x04mdat",
    "mkv": b"\x1a\x45\xdf\xa3\x01\x00",
    "avi": RIFF + b"AVI LIST",
    "mpeg-ps": b"\x00\x00\x01\xba\x44\x00\x04\x00",
    "mpeg-ts": TS,
    "m2ts": b"\x00\x00\x00\x00G" + b"\x00" * 191 + b"G" + b"\x00" * 100,
    "wmv": bytes.fromhex("3026b2758e66cf11a6d900aa0062ce6c"),
    "flv": b"FLV\x01\x05\x00\x00\x00",
}

REJECTED = {
    "exe": b"MZ\x90\x00\x03\x00\x00\x00",
    "elf": b"\x7fELF\x02\x01\x01\x00",
    "svg": b'<svg xmlns="http://www.w3.org/2000/svg"></svg>',
    "xml": b'<?xml version="1.0"?><svg/>',
    "html": b"<!DOCTYPE html><html></html>",
    "pdf": b"%PDF-1.7\n",
    "zip": b"PK\x03\x04\x14\x00\x00\x00",
    "gzip": b"\x1f\x8b\x08\x00\x00\x00\x00\x00",
    "wav": RIFF + b"WAVEfmt ",
    "text": b"hello world, this is a note",
    "text starting with BM": b"BMW is a car maker",
    "ts with one sync byte": b"G" + b"\x00" * 300,
    "text with ftyp": b"<!--ftyp--><svg xmlns='http://www.w3.org/2000/svg'/>",
    "text with ftyp heic": b"<!--ftypheic",
    "text with ftyp isom": b"<!--ftypisom",
    "text with ftyp qt": b"<!--ftypqt  ",
    "text with free": b"<!--free--><html></html>",
    "text with free word": b"The free text file...",
    "utf-8 bom xml with free": b'\xef\xbb\xbf<free><svg xmlns="http://www.w3.org/2000/svg"></svg>',
    "utf-8 bom xml with ftyp": b'\xef\xbb\xbf<ftyp><svg xmlns="http://www.w3.org/2000/svg"></svg>',
    "empty": b"",
    "too short": b"\xff\xd8",
}


@pytest.mark.parametrize("name", ACCEPTED)
def test_accepts_photo_and_video_signatures(name):
    assert is_media(ACCEPTED[name] + PAD)


@pytest.mark.parametrize("name", REJECTED)
def test_rejects_other_content(name):
    assert not is_media(REJECTED[name] + PAD)


def test_detect_file_type_results_are_unchanged():
    assert detect_file_type(b"\xff\xd8\xff\xe0" + PAD) == (".jpg", "image/jpeg")
    assert detect_file_type(FTYP(b"heic") + PAD) == (".heic", "image/heic")
    assert detect_file_type(FTYP(b"qt  ") + PAD) == (".mov", "video/quicktime")
    assert detect_file_type(b"BM" + b"\x00" * 12 + PAD) == (".bmp", "image/bmp")
    assert detect_file_type(RIFF + b"WEBPVP8 ") == (".webp", "image/webp")
    assert detect_file_type(RIFF + b"AVI LIST") == (None, None)
    assert detect_file_type(b"MZ" + PAD) == (None, None)


@pytest.fixture
def user(client, immich):
    login(client)
    immich.requests.clear()
    return client


def post_whole(client, name, data):
    return client.post("/api/upload", data={"item_id": "1234abcd", "session_id": "abcd1234"}, files={"file": (name, data, "image/jpeg")})


def test_exe_renamed_jpg_is_refused_without_calling_immich(user, immich):
    r = post_whole(user, "photo.jpg", REJECTED["exe"] + PAD)
    assert (r.status_code, r.json()) == (415, {"error": "Unsupported file type"})
    assert immich.assets == []


def test_extension_does_not_have_to_match_the_content(user, immich):
    assert post_whole(user, "IMG_0001.jpg", FTYP(b"heic") + PAD).status_code == 200
    assert asset_payload(immich.assets[0]) == FTYP(b"heic") + PAD


@pytest.mark.parametrize("name", ["svg", "wav", "html", "pdf", "zip"])
def test_chunked_upload_is_checked_too(user, immich, name):
    ids = {"item_id": "1234abcd", "session_id": "abcd1234"}
    user.post("/api/upload/chunk", data={**ids, "chunk_index": 0, "total_chunks": 1}, files={"chunk": ("p", REJECTED[name] + PAD)})
    r = user.post("/api/upload/chunk/complete", json={**ids, "name": "a.jpg"})
    assert (r.status_code, r.json()) == (415, {"error": "Unsupported file type"})
    assert immich.assets == []


def test_extension_api_reports_unsupported_files(client, immich):
    bad = REJECTED["svg"] + PAD
    r = client.post("/api/upload/file", files={"file": ("a.jpg", bad, "image/jpeg")})
    assert r.json()["error"] == "Unsupported file type" and r.json()["status"] == "error"
    r = client.post("/api/upload/base64", json={"data": base64.b64encode(bad).decode(), "filename": "a.jpg"})
    assert r.json()["error"] == "Unsupported file type"
    r = client.post("/api/upload/batch", files=[("files", ("a.jpg", bad, "image/jpeg")), ("files", ("b.jpg", JPEG, "image/jpeg"))])
    assert [x["status"] for x in r.json()["results"]] == ["error", "success"]
    assert len(immich.assets) == 1
