"""A guest, or anyone without a login, must not get the admin page or a map of the admin API."""

import asyncio
import re
from pathlib import Path

import pytest

from app import app as app_module
from conftest import login

FRONTEND = Path(__file__).resolve().parent.parent / "frontend"


def assets(page):
    return set(re.findall(r'(?:src|href)="(/static/[^"]+)"', (FRONTEND / page).read_text()))


# Computed from the pages, so an admin file added later is covered too
ADMIN_ONLY = sorted(assets("menu.html") - assets("invite.html") - assets("login.html") - assets("index.html"))
GUEST = sorted(assets("invite.html") | assets("login.html"))


def test_admin_assets_need_a_login(client):
    assert ADMIN_ONLY
    for path in ADMIN_ONLY:
        assert client.get(path).status_code == 404
    login(client)
    for path in ADMIN_ONLY:
        r = client.get(path)
        assert r.status_code == 200 and "private" in r.headers["cache-control"]


@pytest.mark.parametrize("path", ["./menu.js", "//menu.js", "menu.js/", "fonts/../menu.js", "fonts/%2e%2e/menu.js", "menu%2ejs"])
def test_other_spellings_of_the_admin_script_are_refused(client, path):
    assert client.get("/static/" + path).status_code == 404


def test_a_guest_session_is_not_a_login(client, add_invite):
    add_invite("tok")
    assert client.get("/invite/tok").status_code == 200
    assert client.get("/api/invite/tok").status_code == 200
    for path in ADMIN_ONLY:
        assert client.get(path).status_code == 404
    r = client.get("/menu", follow_redirects=False)
    assert r.status_code == 307 and r.headers["location"] == "/login"


def test_logout_closes_the_admin_assets(client):
    login(client)
    client.post("/api/logout")
    assert client.get("/static/menu.js").status_code == 404


def test_html_files_are_not_static_files(client):
    login(client)
    for page in FRONTEND.glob("*.html"):
        assert client.get(f"/static/{page.name}").status_code == 404


def test_guest_assets_stay_open(client):
    for path in GUEST:
        assert client.get(path).status_code == 200


def test_api_docs_are_off(client):
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(path).status_code == 404


def raw_get(path):
    """(status, body) of a GET through the whole app with the path exactly as written: the test client cleans `..` first."""
    sent = []

    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "GET", "scheme": "http",
        "path": path, "raw_path": path.encode(), "query_string": b"", "root_path": "", "headers": [],
        "client": ("127.0.0.1", 1), "server": ("testserver", 80),
    }
    async def run():
        done, calls = asyncio.Event(), []

        async def receive():
            calls.append(1)
            if len(calls) == 1:
                return {"type": "http.request", "body": b"", "more_body": False}
            # FileResponse listens for the client to go away: the second call says so, once the response is out
            await done.wait()
            return {"type": "http.disconnect"}

        async def send(message):
            sent.append(message)
            if message["type"] == "http.response.body" and not message.get("more_body"):
                done.set()

        await asyncio.wait_for(app_module.app(scope, receive, send), 5)

    asyncio.run(run())
    status = next(m["status"] for m in sent if m["type"] == "http.response.start")
    return status, b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")


@pytest.mark.parametrize("path", [
    "/static/../frontend/menu.js", "/static/../frontend/email-editor.js", "/static/fonts/../../frontend/menu.js",
    "/static/../frontend/menu.html", "/static/../frontend/../frontend/index.html",
])
def test_raw_paths_with_dots_do_not_reach_the_admin_files(path):
    assert raw_get(path)[0] == 404


def test_the_raw_path_harness_does_serve_what_is_public():
    status, body = raw_get("/static/../frontend/header.js")
    assert (status, b"__header" in body) == (200, True)
