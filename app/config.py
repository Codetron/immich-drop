"""
Config loader for the Immich Drop Uploader (Python).
Reads ONLY from .env; there is NO runtime mutation from the UI.
"""

from __future__ import annotations
import os
from dataclasses import dataclass
import re
import secrets
from email.utils import parseaddr
from dotenv import load_dotenv

from app.utils import EMAIL_RE


CF_ACCESS_FIELDS = (
    "cf_access_team_domain", "cf_access_aud", "cf_account_id",
    "cf_access_policy_id", "cf_api_token", "cf_access_admin_emails",
)


SMTP_SECURITY_MODES = ("starttls", "tls", "none")


@dataclass
class Settings:
    """App settings loaded from environment variables (.env)."""
    immich_base_url: str
    immich_api_key: str
    album_name: str = ""
    public_upload_page_enabled: bool = False
    public_base_url: str = ""
    state_db: str = ""
    session_secret: str = ""
    log_level: str = "INFO"
    chunked_uploads_enabled: bool = False
    chunk_size_mb: float = 95
    max_upload_size_mb: int = 0
    api_upload_require_auth: bool = False
    gallery_dl_sleep_request: str = "10-25"
    gallery_dl_sleep: str = "5-15"
    gallery_dl_timeout: int = 300
    gallery_dl_reddit_client_id: str = ""
    gallery_dl_reddit_refresh_token: str = ""
    gallery_dl_reddit_user_agent: str = ""
    download_concurrency: int = 1
    instagram_ytdlp_fallback: bool = False
    social_media_uploads: bool = True
    test_connection_enabled: bool = True
    test_connection_show_hostname: bool = True
    cf_access_team_domain: str = ""
    cf_access_aud: str = ""
    cf_account_id: str = ""
    cf_access_policy_id: str = ""
    cf_api_token: str = ""
    cf_access_admin_emails: str = ""
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_security: str = "starttls"
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_from: str = ""

    @property
    def normalized_base_url(self) -> str:
        """Return the base URL without a trailing slash for clean joining and display."""
        return self.immich_base_url.rstrip("/")

    @property
    def access_invites_enabled(self) -> bool:
        """True when every Cloudflare Access variable is set (load_settings refuses a partial set)."""
        return all(getattr(self, f) for f in CF_ACCESS_FIELDS)

    @property
    def smtp_sender(self) -> str:
        """The address of SMTP_FROM, without the display name."""
        return parseaddr(self.smtp_from)[1]

    @property
    def invite_email_enabled(self) -> bool:
        """True when SMTP is configured (load_settings refuses it without email-restricted invites)."""
        return bool(self.smtp_host and self.smtp_from and self.access_invites_enabled)

    def too_large(self, size: int) -> bool:
        """True when size exceeds MAX_UPLOAD_SIZE_MB (0 means no limit)."""
        return 0 < self.max_upload_size_mb * 1024 * 1024 < size

def load_smtp(cf_access_on: bool, public_base_url: str) -> dict:
    """Read the SMTP_* variables; a wrong combination raises ValueError naming variables only."""
    def env(name: str) -> str:
        return os.getenv(name, "").strip()
    host, sender, security = env("SMTP_HOST"), env("SMTP_FROM"), env("SMTP_SECURITY").lower() or "starttls"
    if bool(host) != bool(sender):
        raise ValueError("Invite emails need both SMTP_HOST and SMTP_FROM; missing: " + ("SMTP_FROM" if host else "SMTP_HOST"))
    if host and not cf_access_on:
        raise ValueError("SMTP_HOST needs email-restricted invites: set the CF_* variables too")
    if host and not public_base_url:
        # Without it the link would be built from whatever address the admin happens to use
        raise ValueError("SMTP_HOST needs PUBLIC_BASE_URL: the emailed links are built from it")
    if security not in SMTP_SECURITY_MODES:
        raise ValueError("SMTP_SECURITY must be one of: " + ", ".join(SMTP_SECURITY_MODES))
    if sender and (not EMAIL_RE.match(parseaddr(sender)[1]) or re.search(r"[\x00-\x1f]", sender)):
        raise ValueError("SMTP_FROM must be an address such as noreply@example.com or Name <noreply@example.com>")
    try:
        port = int(env("SMTP_PORT") or "587")
    except ValueError:
        raise ValueError("SMTP_PORT must be a number") from None
    return {
        "smtp_host": host, "smtp_port": port, "smtp_security": security,
        "smtp_username": env("SMTP_USERNAME"), "smtp_password": os.getenv("SMTP_PASSWORD", ""),
        "smtp_from": sender,
    }


def load_settings() -> Settings:
    """Load settings from .env, applying defaults when absent."""
    # Load environment variables from .env once here so importers don't have to
    try:
        load_dotenv()
    except Exception:
        pass
    base = os.getenv("IMMICH_BASE_URL", "http://127.0.0.1:2283/api")
    api_key = os.getenv("IMMICH_API_KEY", "")
    album_name = os.getenv("IMMICH_ALBUM_NAME", "")
    # Safe defaults: disable public uploader and invites unless explicitly enabled
    def as_bool(v: str, default: bool = False) -> bool:
        if v is None:
            return default
        return str(v).strip().lower() in {"1","true","yes","on"}
    public_upload = as_bool(os.getenv("PUBLIC_UPLOAD_PAGE_ENABLED", "false"), False)
    state_db = os.getenv("STATE_DB", "/data/state.db")
    session_secret = os.getenv("SESSION_SECRET") or secrets.token_hex(32)
    log_level = os.getenv("LOG_LEVEL", "INFO").upper()
    chunked_uploads_enabled = as_bool(os.getenv("CHUNKED_UPLOADS_ENABLED", "false"), False)
    try:
        chunk_size_mb = float(os.getenv("CHUNK_SIZE_MB", "95"))
    except ValueError:
        chunk_size_mb = 95
    if chunk_size_mb <= 0:
        chunk_size_mb = 95
    if float(chunk_size_mb).is_integer():
        chunk_size_mb = int(chunk_size_mb)
    try:
        max_upload_size_mb = max(0, int(os.getenv("MAX_UPLOAD_SIZE_MB", "0")))
    except ValueError:
        max_upload_size_mb = 0
    api_upload_require_auth = as_bool(os.getenv("API_UPLOAD_REQUIRE_AUTH", "false"), False)
    gallery_dl_sleep_request = os.getenv("GALLERY_DL_SLEEP_REQUEST", "10-25")
    gallery_dl_sleep = os.getenv("GALLERY_DL_SLEEP", "5-15")
    gallery_dl_reddit_client_id = os.getenv("GALLERY_DL_REDDIT_CLIENT_ID", "").strip()
    gallery_dl_reddit_refresh_token = os.getenv("GALLERY_DL_REDDIT_REFRESH_TOKEN", "").strip()
    gallery_dl_reddit_user_agent = os.getenv("GALLERY_DL_REDDIT_USER_AGENT", "").strip()
    try:
        gallery_dl_timeout = int(os.getenv("GALLERY_DL_TIMEOUT", "300"))
    except ValueError:
        gallery_dl_timeout = 300
    try:
        download_concurrency = int(os.getenv("DOWNLOAD_CONCURRENCY", "1"))
    except ValueError:
        download_concurrency = 1
    instagram_ytdlp_fallback = as_bool(os.getenv("INSTAGRAM_YTDLP_FALLBACK", "false"), False)
    social_media_uploads = as_bool(os.getenv("SOCIAL_MEDIA_UPLOADS_ENABLED", "true"), True)
    test_connection_enabled = as_bool(os.getenv("TEST_CONNECTION_ENABLED", "true"), True)
    test_connection_show_hostname = as_bool(os.getenv("TEST_CONNECTION_SHOW_HOSTNAME", "true"), True)
    cf_access = {f: os.getenv(f.upper(), "").strip() for f in CF_ACCESS_FIELDS}
    missing = [f.upper() for f, v in cf_access.items() if not v]
    if 0 < len(missing) < len(cf_access):
        # Never run half-protected: invites would be open to anyone who has the link
        raise ValueError("Access invites need all of the CF_* variables; missing: " + ", ".join(missing))
    smtp = load_smtp(cf_access_on=not missing, public_base_url=os.getenv("PUBLIC_BASE_URL", "").strip())
    return Settings(
        immich_base_url=base,
        immich_api_key=api_key,
        album_name=album_name,
        public_upload_page_enabled=public_upload,
        public_base_url=os.getenv("PUBLIC_BASE_URL", ""),
        state_db=state_db,
        session_secret=session_secret,
        log_level=log_level,
        chunked_uploads_enabled=chunked_uploads_enabled,
        chunk_size_mb=chunk_size_mb,
        max_upload_size_mb=max_upload_size_mb,
        api_upload_require_auth=api_upload_require_auth,
        gallery_dl_sleep_request=gallery_dl_sleep_request,
        gallery_dl_sleep=gallery_dl_sleep,
        gallery_dl_timeout=gallery_dl_timeout,
        gallery_dl_reddit_client_id=gallery_dl_reddit_client_id,
        gallery_dl_reddit_refresh_token=gallery_dl_reddit_refresh_token,
        gallery_dl_reddit_user_agent=gallery_dl_reddit_user_agent,
        download_concurrency=download_concurrency,
        instagram_ytdlp_fallback=instagram_ytdlp_fallback,
        social_media_uploads=social_media_uploads,
        test_connection_enabled=test_connection_enabled,
        test_connection_show_hostname=test_connection_show_hostname,
        **cf_access,
        **smtp,
    )
