"""Emailing the invite link: settings, the SMTP conversation and the API (a fake SMTP, no network)."""
import logging
import smtplib
from datetime import datetime, timedelta

import pytest

from app import db, invites, mailer, templates
from app.config import load_settings
from conftest import login
from test_cf_access import CF_VARS

SMTP_VARS = ["SMTP_HOST", "SMTP_PORT", "SMTP_SECURITY", "SMTP_USERNAME", "SMTP_PASSWORD", "SMTP_FROM"]
FROM = "noreply@example.com"
GUESTS = "a@example.com,b@example.com"

def build_message(settings, to, lang, link, expires, name="", album=""):
    """The message of one recipient, from the template to the headers."""
    subject, body, used = templates.render(lang, link, expires, name, album)
    return mailer.build_message(settings, mailer.Mail(to, subject, body, used, name))


def send_all(settings, recipients, link, expires, name="", album=""):
    """Render and send to [(address, lang)]; returns the failed addresses."""
    mails = []
    for to, lang in recipients:
        subject, body, used = templates.render(lang, link, expires, name, album)
        mails.append(mailer.Mail(to, subject, body, used, name))
    return mailer._send_all(settings, mails)



class FakeSMTP:
    """Stands in for smtplib.SMTP and SMTP_SSL: records the conversation."""

    instances = []
    connect_error = None
    refuse = set()

    def __init__(self, host, port, **kwargs):
        if FakeSMTP.connect_error:
            raise FakeSMTP.connect_error
        self.host, self.port, self.kwargs = host, port, kwargs
        self.calls, self.sent = [], []
        FakeSMTP.instances.append(self)

    def starttls(self, context=None):
        self.calls.append("starttls")
        self.context = context

    def login(self, user, password):
        self.calls.append(("login", user, password))

    def send_message(self, msg, from_addr=None, to_addrs=None):
        if to_addrs[0] in FakeSMTP.refuse:
            raise smtplib.SMTPRecipientsRefused({to_addrs[0]: (550, b"no")})
        self.sent.append((msg, from_addr, to_addrs))

    def quit(self):
        self.calls.append("quit")

    def close(self):
        self.calls.append("close")


@pytest.fixture
def smtp(monkeypatch, settings):
    """SMTP configured on the settings and replaced by the fake."""
    FakeSMTP.instances, FakeSMTP.connect_error, FakeSMTP.refuse = [], None, set()
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(smtplib, "SMTP_SSL", type("FakeSMTPSSL", (FakeSMTP,), {"ssl": True}))
    vars(settings).update(smtp_host="smtp.example.com", smtp_from=FROM)
    return FakeSMTP


@pytest.fixture
def admin(cf, smtp, client):
    login(client)
    return client


def create(admin, **body):
    return admin.post("/api/invites", json={"maxUses": -1, "emails": GUESTS, **body})


def sent():
    return [m for i in FakeSMTP.instances for m in i.sent]


# --- settings ---

@pytest.fixture
def env(monkeypatch):
    for v in CF_VARS + SMTP_VARS + ["PUBLIC_BASE_URL"]:
        monkeypatch.delenv(v, raising=False)
    return monkeypatch.setenv


def with_cf(env):
    for v in CF_VARS:
        env(v, "x")
    env("PUBLIC_BASE_URL", "https://drop.example.com")


def test_email_off_by_default(env):
    with_cf(env)
    assert load_settings().invite_email_enabled is False


def test_email_on_with_defaults(env):
    with_cf(env)
    env("SMTP_HOST", "smtp.example.com")
    env("SMTP_FROM", FROM)
    s = load_settings()
    assert (s.invite_email_enabled, s.smtp_port, s.smtp_security) == (True, 587, "starttls")


def test_email_needs_the_public_base_url(env, monkeypatch):
    with_cf(env)
    monkeypatch.delenv("PUBLIC_BASE_URL")
    env("SMTP_HOST", "smtp.example.com")
    env("SMTP_FROM", FROM)
    with pytest.raises(ValueError, match="PUBLIC_BASE_URL"):
        load_settings()


@pytest.mark.parametrize("given, missing", [("SMTP_HOST", "SMTP_FROM"), ("SMTP_FROM", "SMTP_HOST")])
def test_host_and_from_come_together(env, given, missing):
    with_cf(env)
    env(given, "smtp.example.com" if given == "SMTP_HOST" else FROM)
    with pytest.raises(ValueError, match=missing):
        load_settings()


@pytest.mark.parametrize("name, value", [
    ("SMTP_SECURITY", "ssl"), ("SMTP_PORT", "abc"), ("SMTP_FROM", "Name <not an address>"), ("SMTP_FROM", "no address"),
])
def test_bad_values_fail_at_startup_naming_the_variable(env, name, value):
    with_cf(env)
    env("SMTP_HOST", "smtp.example.com")
    env("SMTP_FROM", FROM)
    env("SMTP_PASSWORD", "hunter2")
    env(name, value)
    with pytest.raises(ValueError, match=name) as e:
        load_settings()
    assert "hunter2" not in str(e.value)


def test_sender_may_have_a_name(env):
    with_cf(env)
    env("SMTP_HOST", "smtp.example.com")
    env("SMTP_FROM", "Photo Drop <noreply@example.com>")
    s = load_settings()
    assert (s.invite_email_enabled, s.smtp_sender) == (True, "noreply@example.com")


def test_smtp_needs_email_restricted_invites(env):
    env("SMTP_HOST", "smtp.example.com")
    env("SMTP_FROM", FROM)
    with pytest.raises(ValueError, match="CF_"):
        load_settings()


def test_feature_needs_access_invites(settings):
    vars(settings).update(smtp_host="smtp.example.com", smtp_from=FROM, cf_api_token="")
    assert settings.invite_email_enabled is False


def test_config_exposes_the_flag(client, cf, smtp):
    assert client.get("/api/config").json()["invite_email_enabled"] is True


# --- the SMTP conversation ---

def test_the_mailer_sends_ready_content_without_templates(settings, smtp):
    assert mailer._send_all(settings, [mailer.Mail("a@example.com", "Hi", "Body {link}", "en")]) == []
    msg = decoded(smtp.instances[0].sent[0][0])
    assert (msg["Subject"], msg["To"], msg.get_content().strip()) == ("Hi", "a@example.com", "Body {link}")


@pytest.mark.parametrize("security, ssl_class, starttls", [("starttls", False, True), ("tls", True, False), ("none", False, False)])
def test_security_modes(settings, smtp, security, ssl_class, starttls):
    settings.smtp_security = security
    assert send_all(settings, [("a@example.com", "en")], "https://x/invite/t", None) == []
    server = smtp.instances[0]
    assert getattr(type(server), "ssl", False) is ssl_class
    assert ("starttls" in server.calls) is starttls
    if starttls:
        assert server.context.verify_mode.name == "CERT_REQUIRED" and server.context.check_hostname
    assert server.kwargs["timeout"] == mailer.TIMEOUT
    assert server.kwargs["local_hostname"] == "example.com"


@pytest.mark.parametrize("username, logins", [("", []), ("robot", [("login", "robot", "pw")])])
def test_login_only_with_a_username(settings, smtp, username, logins):
    vars(settings).update(smtp_username=username, smtp_password="pw")
    send_all(settings, [("a@example.com", "en")], "https://x/invite/t", None)
    assert [c for c in smtp.instances[0].calls if isinstance(c, tuple)] == logins


def test_one_message_per_recipient_and_no_cross_disclosure(settings, smtp):
    assert send_all(settings, [("a@example.com", "en"), ("b@example.com", "it")], "https://x/invite/t", None) == []
    assert len(smtp.instances) == 1
    for msg, from_addr, to_addrs in sent():
        assert from_addr == FROM and len(to_addrs) == 1
        assert msg["To"] == to_addrs[0] and msg["Cc"] is None and msg["Bcc"] is None
        other = "b@example.com" if to_addrs[0] == "a@example.com" else "a@example.com"
        assert other not in msg.as_string()
        assert msg["Date"] and msg["Message-ID"].endswith("@example.com>")
        assert not msg.is_multipart() and msg.get_content_type() == "text/plain"


def test_partial_failure_goes_on(settings, smtp):
    smtp.refuse = {"a@example.com"}
    assert send_all(settings, [("a@example.com", "en"), ("b@example.com", "it")], "https://x/invite/t", None) == ["a@example.com"]
    assert [to for _, _, (to,) in sent()] == ["b@example.com"]


@pytest.mark.parametrize("where", ["connect", "login"])
def test_connection_or_login_failure_fails_all(settings, smtp, where):
    if where == "connect":
        smtp.connect_error = OSError("down")
    else:
        settings.smtp_username = "robot"
        smtp.login = lambda self, *a: (_ for _ in ()).throw(smtplib.SMTPAuthenticationError(535, b"bad"))
    recipients = [("a@example.com", "en"), ("b@example.com", "en")]
    assert send_all(settings, recipients, "https://x/invite/t", None) == ["a@example.com", "b@example.com"]
    assert sent() == []


@pytest.mark.parametrize("address", [
    "a@example.com\r\nBcc: x@example.com", "a@example.com>\r\nBcc: x@example.com", "a b@example.com",
    "<a@example.com>", "a@example.com,b@example.com",
])
def test_recipient_cannot_inject_headers(settings, smtp, address):
    assert send_all(settings, [(address, "en")], "https://x/invite/t", None) == [address]
    assert sent() == []


LINK = "https://drop.example.com/invite/abc?x={y}"
TEXTS = {
    "it": ("Invito a caricare le tue foto", "Cloudflare ti manderà un codice da inserire nella pagina. Se non lo vedi, controlla nello spam."),
    "en": ("Invitation to upload your photos", "Cloudflare will email you a code to type on the page. If you don't see it, check your spam folder."),
    "fr": ("Invitation à déposer tes photos", "Cloudflare t'enverra un code à saisir sur la page. Si tu ne le vois pas, regarde dans tes spams."),
}


def decoded(msg):
    """What a mail client shows: the message after it went through the wire format."""
    from email import message_from_bytes, policy
    return message_from_bytes(msg.as_bytes(), policy=policy.default)


@pytest.mark.parametrize("lang", ["it", "en", "fr"])
def test_text_per_language_without_expiry(settings, smtp, lang):
    msg = decoded(build_message(settings, "a@example.com", lang, LINK, None))
    subject, sentence = TEXTS[lang]
    body = msg.get_content()
    assert msg["Subject"] == subject and msg["Content-Language"] == lang
    assert sentence in body and LINK in body.split("\n")
    assert "2030" not in body and body.count("\n\n") == 3


@pytest.mark.parametrize("lang, line", [
    ("it", "Puoi caricarli fino al 31/01/2030 alle 19:00 (CET)."),
    ("en", "You can upload them until 31 January 2030 at 19:00 (CET)."),
    ("fr", "Tu peux les déposer jusqu'au 31/01/2030 à 19:00 (CET)."),
])
def test_expiry_line_in_local_time(settings, smtp, monkeypatch, lang, line):
    import time
    monkeypatch.setenv("TZ", "Europe/Rome")
    time.tzset()
    try:
        msg = build_message(settings, "a@example.com", lang, LINK, "2030-01-31T18:00:00")
    finally:
        monkeypatch.undo()
        time.tzset()
    assert decoded(msg).get_content().rstrip().endswith(line)


def test_expiry_uses_the_server_zone_name(settings, smtp, monkeypatch):
    import time
    monkeypatch.setenv("TZ", "UTC")
    time.tzset()
    try:
        assert templates.expires_text("2030-07-01T18:00:00", "en") == "1 July 2030 at 18:00 (UTC)"
    finally:
        monkeypatch.undo()
        time.tzset()


def test_unknown_language_falls_back_to_english(settings, smtp):
    msg = build_message(settings, "a@example.com", "de", LINK, None)
    assert msg["Subject"] == TEXTS["en"][0]


def test_link_stays_whole_after_transfer_encoding(settings, smtp):
    link = "https://drop.example.com/invite/" + "0123456789abcdef" * 8
    body = decoded(build_message(settings, "a@example.com", "fr", link, None)).get_content()
    assert body.split("\n").count(link) == 1 and "Tu peux les déposer ici :" in body


def test_placeholders_in_the_link_are_left_alone(settings, smtp):
    body = decoded(build_message(settings, "a@example.com", "en", "https://x/{expires}?{link}", None)).get_content()
    assert "https://x/{expires}?{link}" in body


def test_sender_name_goes_in_from_and_the_address_in_the_envelope(settings, smtp):
    settings.smtp_from = "Photo Drop <noreply@example.com>"
    assert send_all(settings, [("a@example.com", "en")], LINK, None) == []
    msg, from_addr, _ = sent()[0]
    assert (msg["From"], from_addr) == ("Photo Drop <noreply@example.com>", "noreply@example.com")
    assert msg["Message-ID"].endswith("@example.com>")


def test_non_ascii_sender_name_is_encoded(settings, smtp):
    settings.smtp_from = "Café Drop <noreply@example.com>"
    msg = decoded(build_message(settings, "a@example.com", "en", LINK, None))
    assert msg["From"].addresses[0].display_name == "Café Drop"


def test_each_guest_gets_their_own_language(settings, smtp):
    send_all(settings, [("a@example.com", "it"), ("b@example.com", "fr")], LINK, None)
    assert [m["Subject"] for m, _, _ in sent()] == [TEXTS["it"][0], TEXTS["fr"][0]]


@pytest.mark.parametrize("value, langs", [
    (["a@example.com", {"email": "B@example.com", "lang": "fr"}], {"b@example.com": "fr"}),
    ("a@example.com, b@example.com", {}),
])
def test_parse_guests(value, langs):
    emails, got = invites.parse_guests(value)
    assert emails == "a@example.com,b@example.com" and got == langs


@pytest.mark.parametrize("value, error", [
    ([{"email": "a@example.com", "lang": "de"}], "invalid_language"),
    ([{"lang": "it"}], "invalid_emails"),
    ([{"email": "nope", "lang": "it"}], "invalid_emails"),
    ([], "emails_required"),
])
def test_parse_guests_errors(value, error):
    with pytest.raises(ValueError, match=error):
        invites.parse_guests(value)


@pytest.mark.parametrize("text", [None, "", "{", "[1]", '"x"', '{"a@example.com": 5}', '{"a@example.com": {"lang": "xx", "sent": "yes"}}'])
def test_broken_info_means_english_and_not_sent(text):
    assert invites.guests("a@example.com", text) == [{"email": "a@example.com", "lang": "en", "sent": False}]


# --- template files ---

@pytest.fixture
def folder(tmp_path, monkeypatch):
    """An empty template folder; the loaded templates are restored after the test."""
    for name in ("TEMPLATES", "LANGS", "DEFAULT_LANG"):
        monkeypatch.setattr(templates, name, getattr(templates, name))
    return tmp_path


def write(folder, name, text=None, raw=None):
    (folder / name).write_bytes(raw if raw is not None else (text or "Subject: S\n\nOpen {link}\n\nUntil {expires}\n").encode())


def test_bundled_languages():
    assert templates.LANGS == ("en", "fr", "it") and templates.DEFAULT_LANG == "en"


def test_a_new_language_file_is_discovered_and_used(folder, settings, smtp):
    write(folder, "en.tmpl")
    write(folder, "PL.TMPL", "Subject: Wyslij zdjecia\nDate: %d.%m.%Y\n\nCześć\n\n{link}\n\nDo {expires}\n")
    write(folder, "pt-br.tmpl")
    write(folder, "notes.txt", "ignored")
    templates.load_templates(folder)
    assert templates.LANGS == ("en", "pl", "pt-br")
    msg = decoded(build_message(settings, "a@example.com", "pl", LINK, "2030-01-31T18:00:00"))
    assert msg["Subject"] == "Wyslij zdjecia" and msg["Content-Language"] == "pl"
    assert msg.get_content() == f"Cześć\n\n{LINK}\n\nDo 31.01.2030\n"


def test_the_config_lists_the_languages_and_the_api_takes_them(folder, admin, add_invite):
    write(folder, "pl.tmpl", "Subject: Wyslij zdjecia\n\nCześć {link}\n")
    templates.load_templates(folder)
    config = admin.get("/api/config").json()
    assert (config["invite_email_langs"], config["invite_email_lang"]) == (["pl"], "pl")
    r = create(admin, sendEmail=True, emails=[{"email": "a@example.com", "lang": "pl"}])
    assert r.json()["emailFailed"] == [] and sent()[0][0]["Subject"] == "Wyslij zdjecia"
    assert create(admin, emails=[{"email": "a@example.com", "lang": "en"}]).json() == {"error": "invalid_language"}


def test_the_config_lists_no_language_when_email_is_off(client, cf):
    assert client.get("/api/config").json()["invite_email_langs"] == []


def test_default_is_english_else_the_first_code(folder):
    write(folder, "it.tmpl")
    write(folder, "fr.tmpl")
    templates.load_templates(folder)
    assert templates.DEFAULT_LANG == "fr"
    assert invites.guests("a@example.com", '{"a@example.com": {"lang": "de"}}')[0]["lang"] == "fr"


def test_a_language_whose_file_is_gone_falls_back_to_the_default(folder, settings, smtp):
    write(folder, "en.tmpl", "Subject: English\n\n{link}\n")
    templates.load_templates(folder)
    assert invites.guests("a@example.com", '{"a@example.com": {"lang": "it"}}')[0]["lang"] == "en"
    assert build_message(settings, "a@example.com", "it", LINK, None)["Subject"] == "English"


def test_the_expires_paragraph_is_left_out_without_an_expiry(folder, settings, smtp):
    write(folder, "en.tmpl", "Subject: S\n\nHi\n{link}\n\nUntil {expires}.\n\nBye\n")
    templates.load_templates(folder)
    without = decoded(build_message(settings, "a@example.com", "en", LINK, None)).get_content()
    with_expiry = decoded(build_message(settings, "a@example.com", "en", LINK, "2030-01-31T18:00:00")).get_content()
    assert without == f"Hi\n{LINK}\n\nBye\n"
    assert "Until 2030-01-31 " in with_expiry and with_expiry.endswith("Bye\n")


def test_bom_and_crlf_are_tolerated(folder):
    write(folder, "en.tmpl", raw=b"\xef\xbb\xbfSubject: S\r\n\r\nOpen {link}\r\n\r\nUntil {expires}\r\n")
    templates.load_templates(folder)
    assert templates.TEMPLATES["en"]["subjects"] == ["S"] and templates.TEMPLATES["en"]["paragraphs"] == ["Open {link}", "Until {expires}"]
    assert templates.TEMPLATES["en"]["date"] == "%Y-%m-%d %H:%M (%Z)"


@pytest.mark.parametrize("name, kwargs, problem", [
    ("en.tmpl", {"text": "\nOpen {link}\n"}, "unknown header"),
    ("en.tmpl", {"text": "Subject:\n\nOpen {link}\n"}, "missing Subject"),
    ("en.tmpl", {"text": "Subject: S\n\nNo placeholder\n"}, "{link}"),
    ("en.tmpl", {"text": "Subject: S\nFrom: x@example.com\n\n{link}\n"}, "unknown header"),
    ("en.tmpl", {"text": "Subject: S\nDate: %Y\nDate: %m\n\n{link}\n"}, "repeated header"),
    ("en.tmpl", {"text": "Subject: Hi {name}\n\n{link}\n"}, "at least one Subject"),
    ("en.tmpl", {"text": "Subject: S\nSubject: Hi {link}\n\n{link}\n"}, "may only use"),
    ("en.tmpl", {"text": "Subject: S\nIntro: Hi {name}\n\n{intro}\n\n{link}\n"}, "at least one Intro"),
    ("en.tmpl", {"text": "Subject: S\nIntro: Until {expires}\n\n{link}\n"}, "may only use"),
    ("en.tmpl", {"text": "Subject: S\n\n{intro}\n\n{link}\n"}, "needs an Intro"),
    ("en.tmpl", {"text": "Subject: S\n\nOpen {link} for {album}\n"}, "other placeholders"),
    ("en.tmpl", {"text": "Subject: S\n\n{link} {expires}\n"}, "other placeholders"),
    ("en.tmpl", {"text": "Subject: Hi\u2028Bcc: x@example.com\n\n{link}\n"}, "one line"),
    ("en.tmpl", {"raw": b"Subject: S\n\n\xff{link}\n"}, "not UTF-8"),
    ("bad code.tmpl", {}, "language code"),
    ("pt_br.tmpl", {}, "language code"),
])
def test_a_bad_file_stops_loading_and_names_the_file(folder, name, kwargs, problem):
    write(folder, name, **kwargs)
    with pytest.raises(ValueError) as e:
        templates.load_templates(folder)
    assert name in str(e.value) and problem in str(e.value)


def test_two_files_for_one_language_stop_loading(folder):
    write(folder, "pl.tmpl")
    write(folder, "PL.tmpl")
    with pytest.raises(ValueError, match="two files"):
        templates.load_templates(folder)


@pytest.mark.parametrize("make", [lambda f: None, lambda f: write(f, "readme.txt", "x")], ids=["empty", "no tmpl"])
def test_no_template_stops_loading(folder, make):
    make(folder)
    with pytest.raises(ValueError, match="No email templates"):
        templates.load_templates(folder)


def test_a_missing_folder_stops_loading(folder):
    with pytest.raises(ValueError, match="No email templates"):
        templates.load_templates(folder / "nope")


def test_a_failed_load_keeps_the_previous_templates(folder):
    write(folder, "en.tmpl", "Subject:\n\n{link}\n")
    with pytest.raises(ValueError):
        templates.load_templates(folder)
    assert templates.LANGS == ("en", "fr", "it")


def test_subject_stays_one_header(folder, settings, smtp):
    write(folder, "en.tmpl", "Subject: Hi Bcc: x@example.com\n\n{link}\n")
    templates.load_templates(folder)
    msg = build_message(settings, "a@example.com", "en", LINK, None)
    assert msg["Bcc"] is None and msg["Subject"] == "Hi Bcc: x@example.com"


# --- inviter name and album ---

NAME, ALBUM = "Anna", "Birthday"


def msg_for(settings, lang="en", name="", album="", expires=None):
    return decoded(build_message(settings, "a@example.com", lang, LINK, expires, name, album))


SUBJECTS = {
    "it": ('Anna ti ha invitato ad aggiungere foto a "Birthday"', "Anna ti ha invitato a caricare le tue foto",
           'Invito ad aggiungere foto a "Birthday"', "Invito a caricare le tue foto"),
    "en": ('Anna invited you to add photos to "Birthday"', "Anna invited you to upload your photos",
           'Invitation to add photos to "Birthday"', "Invitation to upload your photos"),
    "fr": ("Anna t'invite à ajouter des photos à « Birthday »", "Anna t'invite à déposer tes photos",
           "Invitation à ajouter des photos à « Birthday »", "Invitation à déposer tes photos"),
}


@pytest.mark.parametrize("lang", ["it", "en", "fr"])
@pytest.mark.parametrize("n", range(4), ids=["name+album", "name", "album", "neither"])
def test_subject_and_body_per_combination(settings, smtp, lang, n):
    name, album = (NAME if n in (0, 1) else ""), (ALBUM if n in (0, 2) else "")
    msg = msg_for(settings, lang, name, album)
    body = msg.get_content()
    assert msg["Subject"] == SUBJECTS[lang][n]
    assert (NAME in body) == bool(name) and (ALBUM in body) == bool(album)
    assert body.split("\n").count(LINK) == 1 and "Cloudflare" in body
    assert "{" not in body.replace(LINK, "") and "None" not in body


def test_names_with_text_only_in_their_paragraph(settings, smtp):
    body = msg_for(settings, "en", NAME, ALBUM).get_content()
    assert "Anna invited you to upload the photos and videos you took.\n\nAlbum: Birthday\n\n" in body


@pytest.mark.parametrize("lang, named, plain", [
    ("it", "Anna ti ha invitato a caricare le foto e i video che hai fatto.",
     "Hai ricevuto un invito a caricare le foto e i video che hai fatto."),
    ("en", "Anna invited you to upload the photos and videos you took.",
     "You've been invited to upload the photos and videos you took."),
    ("fr", "Anna t'invite à déposer les photos et les vidéos que tu as prises.",
     "Tu as reçu une invitation à déposer les photos et les vidéos que tu as prises."),
])
def test_the_intro_is_there_with_and_without_a_name(settings, smtp, lang, named, plain):
    assert msg_for(settings, lang, NAME, ALBUM).get_content().split("\n\n")[1] == named
    assert msg_for(settings, lang, "", ALBUM).get_content().split("\n\n")[1] == plain
    assert msg_for(settings, lang).get_content().split("\n\n")[1] == plain


def test_from_takes_the_inviters_name_and_keeps_the_address(settings, smtp):
    settings.smtp_from = "Photo Drop <noreply@example.com>"
    assert msg_for(settings, name=NAME)["From"].addresses[0].display_name == NAME
    assert msg_for(settings, name=NAME)["From"].addresses[0].addr_spec == "noreply@example.com"
    assert msg_for(settings)["From"].addresses[0].display_name == "Photo Drop"
    settings.smtp_from = "noreply@example.com"
    assert msg_for(settings)["From"].addresses[0].display_name == ""


@pytest.mark.parametrize("name", ["Zoë Müller", 'Anna "the boss" B.', "Doe, Anna", "Anna <x@evil.example>", "Anna; Bcc: x@example.com"])
def test_odd_names_stay_in_the_display_name(settings, smtp, name):
    msg = msg_for(settings, name=name)
    assert len(msg["From"].addresses) == 1 and msg["From"].addresses[0].addr_spec == "noreply@example.com"
    assert msg["From"].addresses[0].display_name == name and msg["Bcc"] is None


@pytest.mark.parametrize("hostile", ["Anna\r\nBcc: x@example.com", "Anna\u2028Bcc: x@example.com", "Anna\x00\x07\nX: y"])
def test_name_and_album_cannot_inject_headers(settings, smtp, hostile):
    cleaned = invites.parse_sender_name(hostile)
    msg = msg_for(settings, name=cleaned, album=hostile)
    assert msg["Bcc"] is None and msg["X"] is None
    assert "\n" not in cleaned and "\x00" not in cleaned and "\r" not in msg["Subject"]


def test_an_album_called_link_stays_literal(settings, smtp):
    body = msg_for(settings, "en", NAME, "{link}").get_content()
    assert "Album: {link}" in body and body.split("\n").count(LINK) == 1
    assert msg_for(settings, "en", "{expires}", "{name}")["Subject"] == 'Anna invited you'.replace("Anna", "{expires}") + ' to add photos to "{name}"'


def test_album_whitespace_is_collapsed(settings, smtp):
    assert 'to "My   album"' not in msg_for(settings, "en", NAME, "My \n  album")["Subject"]
    assert '"My album"' in msg_for(settings, "en", NAME, "My \n  album")["Subject"]


@pytest.mark.parametrize("value, expected", [
    ("  Anna \t Rossi\n", "Anna Rossi"), ("", ""), (None, ""), ("   ", ""), ("x" * 60, "x" * 60), ("Zoë", "Zoë"),
])
def test_parse_sender_name(value, expected):
    assert invites.parse_sender_name(value) == expected


@pytest.mark.parametrize("value", ["x" * 61, 5, ["a"], {"a": 1}])
def test_parse_sender_name_refuses(value):
    with pytest.raises(ValueError, match="invalid_sender_name"):
        invites.parse_sender_name(value)


def test_a_subject_list_is_tried_in_order(folder, settings, smtp):
    write(folder, "en.tmpl", "Subject: One {name} {album}\nSubject: Two {name}\nSubject: Three\n\n{link}\n")
    templates.load_templates(folder)
    assert [msg_for(settings, name=n, album=a)["Subject"] for n, a in [("A", "B"), ("A", ""), ("", "B"), ("", "")]] == [
        "One A B", "Two A", "Three", "Three"]


def test_create_patch_and_list_keep_the_sender_name(admin, smtp):
    token = create(admin, sendEmail=True, senderName="  Anna \n Rossi ", albumName="Birthday").json()["token"]
    assert listed(admin)["senderName"] == "Anna Rossi"
    msg, from_addr, _ = sent()[0]
    assert (msg["From"], from_addr) == ("Anna Rossi <noreply@example.com>", "noreply@example.com")
    assert msg["Subject"] == 'Anna Rossi invited you to add photos to "Birthday"'
    admin.patch(f"/api/invite/{token}", json={"name": "x"})
    assert listed(admin)["senderName"] == "Anna Rossi"
    admin.patch(f"/api/invite/{token}", json={"senderName": "Bea"})
    assert listed(admin)["senderName"] == "Bea"
    FakeSMTP.instances.clear()
    admin.post(f"/api/invite/{token}/email", json={"emails": ["a@example.com"]})
    assert sent()[0][0]["From"] == "Bea <noreply@example.com>"
    admin.patch(f"/api/invite/{token}", json={"senderName": ""})
    assert listed(admin)["senderName"] == ""


def test_without_a_name_the_list_says_so_and_the_mail_has_none(admin, smtp):
    create(admin, sendEmail=True)
    assert listed(admin)["senderName"] == "" and sent()[0][0]["Subject"] == "Invitation to upload your photos"


@pytest.mark.parametrize("value", ["x" * 61, 5, ["a"]])
def test_invalid_sender_name_is_refused(admin, cf, value):
    r = create(admin, senderName=value)
    assert (r.status_code, r.json()) == (400, {"error": "invalid_sender_name"})
    assert admin.get("/api/invites").json()["items"] == [] and cf.calls == []
    token = create(admin).json()["token"]
    r = admin.patch(f"/api/invite/{token}", json={"senderName": value})
    assert (r.status_code, r.json()) == (400, {"error": "invalid_sender_name"})


def test_an_old_database_gets_the_sender_column(tmp_path):
    import sqlite3
    path = str(tmp_path / "old.db")
    old = sqlite3.connect(path)
    old.execute("CREATE TABLE invites (token TEXT PRIMARY KEY, emails TEXT)")
    old.execute("INSERT INTO invites (token) VALUES ('old')")
    old.commit()
    old.close()
    saved = db._DB_PATH
    try:
        db.configure(path)
        db.init_db()
        conn = db.connect()
        assert conn.execute("SELECT sender_name, email_info FROM invites").fetchone() == (None, None)
        conn.close()
    finally:
        db.configure(saved)


# --- the API ---

def test_create_sends_after_the_invite_is_stored(admin, cf, smtp, settings):
    settings.public_base_url = "https://drop.example.com"
    r = create(admin, sendEmail=True, password="s3cret-pass")
    assert (r.status_code, r.json()["emailFailed"]) == (200, [])
    assert sorted(to for _, _, (to,) in sent()) == ["a@example.com", "b@example.com"]
    token = r.json()["token"]
    for msg, _, _ in sent():
        text = msg.as_string()
        assert f"https://drop.example.com/invite/{token}" in msg.get_content()
        assert "s3cret-pass" not in text and "password" not in text.lower()


def test_create_without_the_flag_sends_nothing(admin, cf):
    r = create(admin)
    assert "emailFailed" not in r.json() and sent() == [] and FakeSMTP.instances == []


def test_create_reports_failed_addresses_and_keeps_the_invite(admin, cf, smtp):
    smtp.refuse = {"b@example.com"}
    r = create(admin, sendEmail=True)
    assert (r.status_code, r.json()["emailFailed"]) == (200, ["b@example.com"])
    assert len(admin.get("/api/invites").json()["items"]) == 1


def test_create_with_the_server_down_keeps_the_invite(admin, cf, smtp):
    smtp.connect_error = OSError("down")
    r = create(admin, sendEmail=True)
    assert (r.status_code, r.json()["emailFailed"]) == (200, ["a@example.com", "b@example.com"])
    assert len(admin.get("/api/invites").json()["items"]) == 1


def test_no_email_when_the_cloudflare_sync_fails(admin, cf, smtp):
    cf.fail = "http"
    r = create(admin, sendEmail=True)
    assert r.status_code == 502 and FakeSMTP.instances == []


def test_send_email_with_the_feature_off_stores_nothing(admin, cf, settings):
    settings.smtp_host = ""
    r = create(admin, sendEmail=True)
    assert (r.status_code, r.json()) == (400, {"error": "invite_email_disabled"})
    assert admin.get("/api/invites").json()["items"] == [] and cf.calls == []


def invite_row(add_invite, **cols):
    return add_invite("tok", owner_user_id="u1", emails=GUESTS, **cols)


def sent_list(item):
    """The addresses a listed invite (or a send response) marks as sent."""
    return [g["email"] for g in item["guests"] if g["sent"]]


def info_of(**langs_sent):
    """email_info JSON: address=(lang, sent)."""
    import json
    return json.dumps({k.replace("_at_", "@").replace("_", "."): {"lang": l, "sent": x} for k, (l, x) in langs_sent.items()})


def sent_to():
    return sorted(to for _, _, (to,) in sent())


def listed(admin):
    return admin.get("/api/invites").json()["items"][0]


def test_send_without_a_body_goes_to_the_addresses_not_sent_yet(admin, add_invite):
    invite_row(add_invite, email_info=info_of(a_at_example_com=("en", True)))
    r = admin.post("/api/invite/tok/email")
    assert (r.status_code, r.json()["emailFailed"], sent_list(r.json())) == (200, [], ["a@example.com", "b@example.com"])
    assert sent_to() == ["b@example.com"] and "/invite/tok" in sent()[0][0].get_content()


def test_partial_failure_then_only_the_failed_one_gets_it(admin, smtp):
    smtp.refuse = {"b@example.com"}
    token = create(admin, sendEmail=True).json()["token"]
    assert sent_list(listed(admin)) == ["a@example.com"]
    smtp.refuse = set()
    FakeSMTP.instances.clear()
    r = admin.post(f"/api/invite/{token}/email")
    assert (r.json()["emailFailed"], sent_to()) == ([], ["b@example.com"])
    assert sent_list(listed(admin)) == ["a@example.com", "b@example.com"]
    FakeSMTP.instances.clear()
    admin.post(f"/api/invite/{token}/email")
    assert FakeSMTP.instances == []


def test_failed_send_does_not_mark_the_address(admin, add_invite, smtp):
    invite_row(add_invite)
    smtp.refuse = {"a@example.com"}
    r = admin.post("/api/invite/tok/email")
    assert (r.json()["emailFailed"], sent_list(r.json())) == (["a@example.com"], ["b@example.com"])


def test_send_for_one_address_and_a_deliberate_second_send(admin, add_invite):
    invite_row(add_invite, email_info=info_of(a_at_example_com=("en", True), b_at_example_com=("en", True)))
    r = admin.post("/api/invite/tok/email", json={"emails": ["B@example.com"]})
    assert (r.status_code, r.json()["emailFailed"], sent_to()) == (200, [], ["b@example.com"])
    assert sent_list(listed(admin)) == ["a@example.com", "b@example.com"]


@pytest.mark.parametrize("emails", [["c@example.com"], ["a@example.com", "c@example.com"], [], "nonsense", [1]])
def test_send_refuses_an_address_not_on_the_invite(admin, add_invite, emails):
    invite_row(add_invite)
    r = admin.post("/api/invite/tok/email", json={"emails": emails})
    assert (r.status_code, r.json()) == (400, {"error": "invalid_emails"})
    assert FakeSMTP.instances == []


def test_create_records_who_got_the_link(admin):
    assert create(admin).status_code == 200 and sent_list(listed(admin)) == []
    create(admin, sendEmail=True)
    assert [sent_list(i) for i in admin.get("/api/invites").json()["items"]].count(["a@example.com", "b@example.com"]) == 1


def test_patch_drops_removed_addresses_from_sent(admin, cf, smtp):
    token = create(admin, sendEmail=True).json()["token"]
    r = admin.patch(f"/api/invite/{token}", json={"emails": ["a@example.com", "c@example.com"]})
    assert r.json()["updated"] == 1
    assert sent_list(listed(admin)) == ["a@example.com"]
    admin.patch(f"/api/invite/{token}", json={"emails": "a@example.com"})
    admin.patch(f"/api/invite/{token}", json={"emails": "a@example.com, b@example.com"})
    assert sent_list(listed(admin)) == ["a@example.com"]


def test_patch_keeps_sent_when_the_emails_do_not_change(admin, cf, smtp):
    token = create(admin, sendEmail=True).json()["token"]
    admin.patch(f"/api/invite/{token}", json={"name": "x", "emails": GUESTS.split(",")})
    assert sent_list(listed(admin)) == ["a@example.com", "b@example.com"]


def test_concurrent_sends_keep_every_update(add_invite, monkeypatch):
    import threading
    import time
    invite_row(add_invite)
    real = invites.guests

    def slow(*args):
        # Whoever has read the row waits here, so the other one is sure to arrive while it is still in
        result = real(*args)
        time.sleep(0.3)
        return result

    monkeypatch.setattr(invites, "guests", slow)
    threads = [threading.Thread(target=invites.update_guests, args=("tok", None, [a])) for a in ("a@example.com", "b@example.com")]
    [t.start() for t in threads]
    [t.join() for t in threads]
    monkeypatch.undo()
    conn = db.connect()
    assert sent_list({"guests": invites.guests(*conn.execute("SELECT emails, email_info FROM invites").fetchone())}) == ["a@example.com", "b@example.com"]
    conn.close()


def test_old_database_gets_the_column(tmp_path):
    import sqlite3
    path = str(tmp_path / "old.db")
    old = sqlite3.connect(path)
    old.execute("CREATE TABLE invites (token TEXT PRIMARY KEY, album_id TEXT, album_name TEXT, max_uses INTEGER, used_count INTEGER, expires_at TEXT, created_at TEXT)")
    old.execute("INSERT INTO invites (token) VALUES ('old')")
    old.commit()
    old.close()
    saved = db._DB_PATH
    try:
        db.configure(path)
        db.init_db()
        conn = db.connect()
        assert conn.execute("SELECT COALESCE(email_info,''), token FROM invites").fetchone() == ("", "old")
        conn.close()
    finally:
        db.configure(saved)


def test_languages_are_stored_and_used(admin, smtp):
    r = create(admin, sendEmail=True, emails=["a@example.com", {"email": "b@example.com", "lang": "fr"}])
    assert r.json()["emailFailed"] == []
    assert [(m["To"], m["Subject"]) for m, _, _ in sent()] == [("a@example.com", TEXTS["en"][0]), ("b@example.com", TEXTS["fr"][0])]
    assert [(g["email"], g["lang"]) for g in listed(admin)["guests"]] == [("a@example.com", "en"), ("b@example.com", "fr")]


def test_invalid_language_stores_nothing(admin, cf):
    r = create(admin, emails=[{"email": "a@example.com", "lang": "de"}])
    assert (r.status_code, r.json()) == (400, {"error": "invalid_language"})
    assert admin.get("/api/invites").json()["items"] == [] and cf.calls == []


def test_patch_keeps_language_and_state_for_plain_strings(admin, cf):
    token = create(admin, emails=[{"email": "a@example.com", "lang": "it"}]).json()["token"]
    admin.post(f"/api/invite/{token}/email", json={"emails": ["a@example.com"]})
    admin.patch(f"/api/invite/{token}", json={"name": "x", "emails": ["a@example.com", "c@example.com"]})
    assert listed(admin)["guests"] == [{"email": "a@example.com", "lang": "it", "sent": True},
                                       {"email": "c@example.com", "lang": "en", "sent": False}]


def test_changing_only_the_language_keeps_the_cloudflare_list_and_sent(admin, cf):
    token = create(admin, emails=["a@example.com"]).json()["token"]
    admin.post(f"/api/invite/{token}/email", json={"emails": ["a@example.com"]})
    cf.calls.clear()
    r = admin.patch(f"/api/invite/{token}", json={"emails": [{"email": "a@example.com", "lang": "fr"}]})
    assert r.status_code == 200
    assert listed(admin)["guests"] == [{"email": "a@example.com", "lang": "fr", "sent": True}]
    assert cf.puts == []


def test_patch_rejects_an_invalid_language(admin, cf):
    token = create(admin, emails=["a@example.com"]).json()["token"]
    r = admin.patch(f"/api/invite/{token}", json={"emails": [{"email": "a@example.com", "lang": "xx"}]})
    assert (r.status_code, r.json()) == (400, {"error": "invalid_language"})


def test_send_with_a_language_saves_it_and_uses_it(admin, add_invite):
    invite_row(add_invite)
    r = admin.post("/api/invite/tok/email", json={"emails": [{"email": "a@example.com", "lang": "it"}]})
    assert r.status_code == 200 and sent()[0][0]["Subject"] == TEXTS["it"][0]
    assert [g["lang"] for g in listed(admin)["guests"]] == ["it", "en"]
    r = admin.post("/api/invite/tok/email", json={"emails": [{"email": "b@example.com", "lang": "xx"}]})
    assert (r.status_code, r.json()) == (400, {"error": "invalid_language"})


def test_broken_email_info_in_the_database_is_not_an_error(admin, add_invite):
    invite_row(add_invite, email_info="{not json")
    assert [g["lang"] for g in listed(admin)["guests"]] == ["en", "en"]
    assert admin.post("/api/invite/tok/email").json()["emailFailed"] == []


def test_resend_needs_login(client, cf, smtp, add_invite):
    invite_row(add_invite)
    assert client.post("/api/invite/tok/email").status_code == 401
    assert FakeSMTP.instances == []


def test_resend_is_for_the_owner_only(admin, add_invite):
    add_invite("tok", owner_user_id="someone-else", emails=GUESTS)
    r = admin.post("/api/invite/tok/email")
    assert (r.status_code, r.json()) == (403, {"error": "forbidden"})
    assert FakeSMTP.instances == []


def test_resend_with_the_feature_off(admin, add_invite, settings):
    invite_row(add_invite)
    settings.smtp_host = ""
    r = admin.post("/api/invite/tok/email")
    assert (r.status_code, r.json()) == (400, {"error": "invite_email_disabled"})


def test_resend_needs_addresses(admin, add_invite):
    add_invite("tok", owner_user_id="u1")
    assert admin.post("/api/invite/tok/email").json() == {"error": "invite_no_emails"}


@pytest.mark.parametrize("cols", [
    {"disabled": 1},
    {"expires_at": (datetime.utcnow() - timedelta(days=1)).replace(microsecond=0).isoformat()},
    {"max_uses": 2, "used_count": 2},
    {"max_uses": 1, "claimed": 1},
], ids=["disabled", "expired", "used_up", "claimed"])
def test_resend_refuses_an_inactive_invite(admin, add_invite, cols):
    invite_row(add_invite, **cols)
    r = admin.post("/api/invite/tok/email")
    assert (r.status_code, r.json()) == (400, {"error": "invite_inactive"})
    assert FakeSMTP.instances == []


def test_logs_hold_no_address_link_or_credential(admin, cf, smtp, settings, caplog):
    """Every log line of the app, not only the mailer's, while sends succeed, fail and the server is down."""
    vars(settings).update(smtp_username="robot", smtp_password="hunter2")
    smtp.refuse = {"b@example.com"}
    with caplog.at_level(logging.DEBUG):
        token = create(admin, sendEmail=True, password="s3cret-pass").json()["token"]
        smtp.connect_error = OSError("down to smtp.example.com")
        admin.post(f"/api/invite/{token}/email")
    mine = "".join(r.getMessage() + (r.exc_text or "") for r in caplog.records if r.name.startswith("immich_drop"))
    assert "Invite email" in mine and "OSError" in mine
    for secret in ("example.com", token, "hunter2", "robot", "s3cret-pass"):
        assert secret not in mine


# --- review findings ---

@pytest.mark.parametrize("value", ["<b@example.com>", '"b"@example.com', "Name <b@example.com>"])
def test_one_strict_address_rule(value):
    with pytest.raises(ValueError, match="invalid_emails"):
        invites.parse_guests([value])
    with pytest.raises(ValueError, match="invalid_emails"):
        invites.parse_guests(value)


def test_the_sender_address_follows_the_same_rule(env):
    with_cf(env)
    env("SMTP_HOST", "smtp.example.com")
    env("SMTP_FROM", "<a@example.com>>")
    with pytest.raises(ValueError, match="SMTP_FROM"):
        load_settings()


def test_send_refused_when_cloudflare_cannot_be_updated(admin, add_invite, cf):
    invite_row(add_invite)
    cf.fail = "refused"
    r = admin.post("/api/invite/tok/email")
    assert (r.status_code, r.json()) == (502, {"error": "access_sync_refused", "rejected": ["a@example.com", "b@example.com"]})
    assert sent() == [] and sent_list(listed(admin)) == []
    cf.fail = None
    r = admin.post("/api/invite/tok/email")
    assert (r.status_code, sent_to()) == (200, ["a@example.com", "b@example.com"])


def test_a_failure_to_save_the_sent_state_is_not_a_failed_send(admin, add_invite, monkeypatch, caplog):
    invite_row(add_invite)
    def broken(*args, **kwargs):
        raise RuntimeError("disk full")
    monkeypatch.setattr(invites, "update_guests", broken)
    r = admin.post("/api/invite/tok/email")
    assert (r.status_code, r.json()["emailFailed"], sent_to()) == (200, [], ["a@example.com", "b@example.com"])
    assert "RuntimeError" in caplog.text and "disk full" not in caplog.text


def test_an_invite_deleted_during_the_send_is_no_error(admin, add_invite, monkeypatch):
    invite_row(add_invite)
    real = mailer.send
    async def send_then_delete(s, mails):
        failed = await real(s, mails)
        conn = db.connect()
        conn.execute("DELETE FROM invites")
        conn.commit()
        conn.close()
        return failed
    monkeypatch.setattr(mailer, "send", send_then_delete)
    r = admin.post("/api/invite/tok/email")
    assert (r.status_code, r.json()["emailFailed"], r.json()["guests"]) == (200, [], [])


def test_an_expiry_the_clock_cannot_show_is_left_out(monkeypatch):
    import time
    monkeypatch.setenv("TZ", "UTC-2")
    time.tzset()
    try:
        subject, body, _ = templates.render("en", LINK, "9999-12-31T23:59:59")
    finally:
        monkeypatch.undo()
        time.tzset()
    assert "9999" not in body and LINK in body


@pytest.mark.parametrize("where", ["Subject: Hi {nme}\n\n{link}\n", "Subject: Hi\nIntro: {x}\n\n{link}\n", "Subject: Hi\n\n{link}\n\nBye {lnk}\n"])
def test_an_unknown_placeholder_is_refused_naming_file_and_word(folder, where):
    write(folder, "en.tmpl", where)
    with pytest.raises(ValueError, match=r"en\.tmpl.*unknown placeholder \{(nme|x|lnk)\}"):
        templates.load_templates(folder)
