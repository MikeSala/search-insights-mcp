"""Auth: OAuth2 user-flow (default) or Service Account (fallback)."""

from __future__ import annotations

import json
import os
from pathlib import Path

from google.auth.credentials import AnonymousCredentials
from google.auth.transport.requests import Request
from google.oauth2 import service_account
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

SCOPES = [
    "https://www.googleapis.com/auth/webmasters.readonly",
    "https://www.googleapis.com/auth/analytics.readonly",
]
CONFIG_DIR = Path.home() / ".config" / "search-insights-mcp"
SA_KEY_PATH = CONFIG_DIR / "sa-key.json"
OAUTH_CLIENT_PATH = CONFIG_DIR / "oauth-client.json"
OAUTH_TOKENS_PATH = CONFIG_DIR / "oauth-tokens.json"
API_KEY_PATH = CONFIG_DIR / "api-key"


def _resolve(path_env: str, default: Path) -> Path:
    v = os.environ.get(path_env)
    return Path(v).expanduser() if v else default


def _load_oauth_creds() -> Credentials:
    client_path = _resolve("SEARCH_INSIGHTS_OAUTH_CLIENT", OAUTH_CLIENT_PATH)
    tokens_path = _resolve("SEARCH_INSIGHTS_OAUTH_TOKENS", OAUTH_TOKENS_PATH)

    creds: Credentials | None = None
    if tokens_path.exists():
        info = json.loads(tokens_path.read_text())
        # Tokens granted before a scope was added (e.g. GA4) must go through
        # the consent flow again, refreshing them would keep the old scopes.
        if set(SCOPES).issubset(info.get("scopes") or []):
            creds = Credentials.from_authorized_user_info(info, SCOPES)

    if creds and creds.valid:
        return creds

    if creds and creds.expired and creds.refresh_token:
        creds.refresh(Request())
        tokens_path.write_text(creds.to_json())
        tokens_path.chmod(0o600)
        return creds

    if not client_path.exists():
        raise RuntimeError(
            f"OAuth client not found at {client_path}. "
            "Download Desktop OAuth client JSON from Google Cloud Console "
            "(APIs & Services → Credentials → Create Credentials → OAuth client ID → Desktop app) "
            f"and place it at {client_path}, or set SEARCH_INSIGHTS_OAUTH_CLIENT env var. "
            "See README for the full setup."
        )

    flow = InstalledAppFlow.from_client_secrets_file(str(client_path), SCOPES)
    creds = flow.run_local_server(
        port=0,
        prompt="consent",
        access_type="offline",
        open_browser=True,
    )
    tokens_path.parent.mkdir(parents=True, exist_ok=True)
    tokens_path.write_text(creds.to_json())
    tokens_path.chmod(0o600)
    return creds


def _load_sa_creds() -> service_account.Credentials:
    key_path = _resolve("SEARCH_INSIGHTS_SA_KEY", SA_KEY_PATH)
    if not key_path.exists():
        raise RuntimeError(
            f"Service Account key not found at {key_path}. "
            "Set SEARCH_INSIGHTS_SA_KEY env var or place the JSON at the default path."
        )
    return service_account.Credentials.from_service_account_file(
        str(key_path), scopes=SCOPES
    )


def _get_creds():
    mode = os.environ.get("SEARCH_INSIGHTS_AUTH", "oauth").lower()
    if mode == "sa":
        return _load_sa_creds()
    if mode == "oauth":
        return _load_oauth_creds()
    raise RuntimeError(
        f"Unknown SEARCH_INSIGHTS_AUTH mode: {mode!r} (expected 'oauth' or 'sa')"
    )


def get_service():
    return build(
        "searchconsole", "v1", credentials=_get_creds(), cache_discovery=False
    )


def get_ga4_data_service():
    return build(
        "analyticsdata", "v1beta", credentials=_get_creds(), cache_discovery=False
    )


def get_ga4_admin_service():
    return build(
        "analyticsadmin", "v1beta", credentials=_get_creds(), cache_discovery=False
    )


def _api_key(required: bool) -> str | None:
    key = os.environ.get("SEARCH_INSIGHTS_API_KEY")
    if not key:
        key_path = _resolve("SEARCH_INSIGHTS_API_KEY_FILE", API_KEY_PATH)
        if key_path.exists():
            key = key_path.read_text().strip()
    if required and not key:
        raise RuntimeError(
            f"API key not found. Create one in Google Cloud Console "
            "(APIs & Services → Credentials → Create Credentials → API key), "
            f"enable the API and put the key in {API_KEY_PATH} or SEARCH_INSIGHTS_API_KEY."
        )
    return key


def get_psi_service():
    # PageSpeed Insights works without a key, but anonymous quota is very low.
    key = _api_key(required=False)
    if key:
        return build("pagespeedonline", "v5", developerKey=key, cache_discovery=False)
    return build(
        "pagespeedonline", "v5", credentials=AnonymousCredentials(), cache_discovery=False
    )


def get_crux_service():
    return build(
        "chromeuxreport", "v1", developerKey=_api_key(required=True), cache_discovery=False
    )
