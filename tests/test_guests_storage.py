"""The guests of an invite live in their own table: migration from the old column, foreign keys and cascades."""
import logging
import sqlite3

import pytest

from app import db, invites
from conftest import login

# The invites table of v1.11.0-codetron.3, with the `emails` column holding a comma list
OLD_SCHEMA = (
    "CREATE TABLE invites (token TEXT PRIMARY KEY, album_id TEXT, album_name TEXT, max_uses INTEGER DEFAULT 1, "
    "used_count INTEGER DEFAULT 0, expires_at TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP, claimed INTEGER DEFAULT 0, "
    "claimed_at TEXT, claimed_by_session TEXT, password_hash TEXT, owner_user_id TEXT, owner_email TEXT, owner_name TEXT, "
    "name TEXT, disabled INTEGER DEFAULT 0, allow_url_uploads INTEGER DEFAULT 0, emails TEXT)"
)
OLD_ROWS = {
    "many": "a@example.com,b@example.com,c@example.com",
    "one": "single@example.com",
    "upper": "Upper@Example.COM, lower@example.com",
    "bad": "<x@example.com>,ok@example.com,nope",
    "empty": "",
    "null": None,
}


@pytest.fixture
def old_db(tmp_path):
    """A state database as the last release left it, in use for the test."""
    path = str(tmp_path / "old.db")
    conn = sqlite3.connect(path)
    conn.execute(OLD_SCHEMA)
    conn.executemany("INSERT INTO invites (token, emails) VALUES (?,?)", OLD_ROWS.items())
    conn.commit()
    conn.close()
    saved = db._DB_PATH
    db.configure(path)
    yield path
    db.configure(saved)


def guests_in_db():
    conn = db.connect()
    rows = conn.execute("SELECT invite_token, email, lang, sent FROM invite_guests ORDER BY invite_token, email").fetchall()
    conn.close()
    return rows


def columns():
    conn = db.connect()
    names = {r[1] for r in conn.execute("PRAGMA table_info(invites)")}
    conn.close()
    return names


EXPECTED = [
    ("bad", "ok@example.com", None, 0),
    ("many", "a@example.com", None, 0), ("many", "b@example.com", None, 0), ("many", "c@example.com", None, 0),
    ("one", "single@example.com", None, 0),
    ("upper", "lower@example.com", None, 0), ("upper", "upper@example.com", None, 0),
]


def test_sqlite_can_drop_a_column():
    assert sqlite3.sqlite_version_info >= (3, 35)


def test_old_emails_become_guests_and_the_column_goes(old_db, caplog):
    with caplog.at_level(logging.INFO):
        db.init_db()
    assert guests_in_db() == EXPECTED
    assert "emails" not in columns()
    # The count of what was skipped is logged, the addresses are not
    assert "Moved 7 invite emails" in caplog.text and "2 not valid" in caplog.text
    assert "example.com" not in caplog.text


def test_migration_twice_changes_nothing(old_db):
    db.init_db()
    db.init_db()
    assert guests_in_db() == EXPECTED


def test_a_crash_between_the_inserts_and_the_drop_loses_and_duplicates_nothing(old_db, monkeypatch, caplog):
    def crash(conn):
        raise RuntimeError("power cut")
    monkeypatch.setattr(db, "_drop_emails", crash)
    with pytest.raises(RuntimeError), caplog.at_level(logging.ERROR):
        db.init_db()
    # All or nothing: the column is still there, no guest was kept, and the log names the error type only
    assert "emails" in columns() and guests_in_db() == []
    assert "RuntimeError" in caplog.text and "power cut" not in caplog.text and "example.com" not in caplog.text
    monkeypatch.undo()
    db.init_db()
    assert guests_in_db() == EXPECTED


def test_rows_inserted_before_a_crash_are_not_duplicated_by_the_retry(old_db):
    conn = db.connect()
    conn.execute("CREATE TABLE IF NOT EXISTS invite_guests (invite_token TEXT NOT NULL REFERENCES invites(token) ON DELETE CASCADE, email TEXT NOT NULL, lang TEXT, sent INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (invite_token, email))")
    conn.execute("INSERT INTO invite_guests (invite_token, email, sent) VALUES ('one', 'single@example.com', 1)")
    conn.commit()
    conn.close()
    db.init_db()
    assert [g for g in guests_in_db() if g[0] == "one"] == [("one", "single@example.com", None, 1)]


def test_a_failed_migration_stops_the_startup(old_db, monkeypatch):
    monkeypatch.setattr(db, "_drop_emails", lambda conn: conn.execute("SELECT * FROM missing_table"))
    with pytest.raises(sqlite3.OperationalError):
        db.init_db()


def test_the_normal_connection_enforces_foreign_keys():
    conn = db.connect()
    assert conn.execute("PRAGMA foreign_keys").fetchone() == (1,)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO invite_guests (invite_token, email) VALUES ('nobody', 'a@example.com')")
    conn.close()


def count():
    return len(guests_in_db())


def test_deleting_an_invite_deletes_its_guests(add_invite):
    add_invite("a", emails="a@example.com,b@example.com")
    add_invite("b", emails="c@example.com")
    conn = db.connect()
    conn.execute("DELETE FROM invites WHERE token = 'a'")
    conn.commit()
    conn.close()
    assert guests_in_db() == [("b", "c@example.com", None, 0)]


def test_bulk_delete_deletes_the_guests(cf, client, add_invite):
    login(client)
    add_invite("a", owner_user_id="u1", emails="a@example.com")
    add_invite("b", owner_user_id="u1", emails="b@example.com")
    assert client.post("/api/invites/delete", json={"tokens": ["a"]}).status_code == 200
    assert guests_in_db() == [("b", "b@example.com", None, 0)]


def test_a_failed_create_leaves_no_guest_behind(cf, client):
    login(client)
    cf.fail = "http"
    assert client.post("/api/invites", json={"maxUses": -1, "emails": "a@example.com,b@example.com"}).status_code == 502
    assert count() == 0


def test_an_invite_without_guests_lets_nobody_in(cf, client, add_invite):
    add_invite("tok", owner_user_id="u1")
    assert invites.usable_emails() == set() and invites.allows("tok", "a@example.com") is False
    assert invites.allows("no-such-invite", "a@example.com") is None


@pytest.mark.parametrize("cols", [{"disabled": 1}, {"expires_at": "2000-01-01T00:00:00"}, {"max_uses": 2, "used_count": 2}])
def test_only_the_guests_of_usable_invites_are_listed(add_invite, cols):
    add_invite("dead", emails="dead@example.com", **cols)
    add_invite("live", emails="live@example.com")
    assert invites.usable_emails() == {"live@example.com"}


def test_patch_keeps_language_and_state_of_known_addresses(admin_with_guests):
    admin, token = admin_with_guests
    assert admin.patch(f"/api/invite/{token}", json={"emails": ["b@example.com", "new@example.com"]}).status_code == 200
    assert guests_in_db() == [(token, "b@example.com", "fr", 1), (token, "new@example.com", None, 0)]


@pytest.fixture
def admin_with_guests(cf, client, add_invite):
    login(client)
    add_invite("tok", owner_user_id="u1", emails="a@example.com,b@example.com", email_info='{"a@example.com": {"lang": "it"}, "b@example.com": {"lang": "fr", "sent": true}}')
    return client, "tok"


def test_another_owner_cannot_change_the_guests(cf, client, add_invite):
    login(client)
    add_invite("tok", owner_user_id="someone-else", emails="a@example.com")
    assert client.patch("/api/invite/tok", json={"emails": ["z@example.com"]}).status_code == 404
    assert guests_in_db() == [("tok", "a@example.com", None, 0)]
