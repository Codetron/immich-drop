"""A guest, or anyone without a login, must not get the admin page or a map of the admin API."""

import re
from pathlib import Path

import pytest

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
