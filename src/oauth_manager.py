"""OAuth 2.0 User Context (PKCE + Refresh Token) manager for X API v2."""

from __future__ import annotations

import base64
import hashlib
import logging
import secrets
from dataclasses import dataclass
from urllib.parse import urlencode

import requests

logger = logging.getLogger(__name__)

X_AUTH_URL = "https://x.com/i/oauth2/authorize"
X_TOKEN_URL = "https://api.x.com/2/oauth2/token"
X_USERS_ME_URL = "https://api.x.com/2/users/me"

REQUIRED_SCOPES: tuple[str, ...] = (
    "tweet.read",
    "tweet.write",
    "users.read",
    "offline.access",
)
MEDIA_SCOPE = "media.write"


class OAuthError(Exception):
    """Raised when OAuth 2.0 validation, authorization, or refresh fails."""


@dataclass(frozen=True)
class OAuthTokenBundle:
    """OAuth 2.0 token response bundle (never log or serialize raw tokens)."""

    access_token: str
    refresh_token: str
    token_type: str
    expires_in: int
    scope: str
    rotated: bool


def generate_pkce_pair() -> tuple[str, str]:
    """Generate a cryptographically secure (code_verifier, code_challenge) pair (S256)."""
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def build_authorization_url(
    client_id: str,
    redirect_uri: str,
    state: str,
    code_challenge: str,
    include_media_scope: bool = True,
) -> str:
    """Build the OAuth 2.0 Authorization Code + PKCE consent URL."""
    scopes = list(REQUIRED_SCOPES)
    if include_media_scope:
        scopes.append(MEDIA_SCOPE)
    params = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "scope": " ".join(scopes),
        "state": state,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
    }
    return f"{X_AUTH_URL}?{urlencode(params)}"


class XOAuth2Manager:
    """Manages X API v2 OAuth 2.0 User Context token validation and refresh."""

    def __init__(
        self,
        client_id: str,
        client_secret: str = "",
        session: requests.Session | None = None,
        timeout: int = 20,
    ) -> None:
        self.client_id = client_id
        self.client_secret = client_secret
        self.session = session or requests.Session()
        self.timeout = timeout

    def _basic_auth_header(self) -> dict[str, str]:
        if not self.client_secret:
            return {}
        creds = f"{self.client_id}:{self.client_secret}".encode("utf-8")
        encoded = base64.b64encode(creds).decode("ascii")
        return {"Authorization": f"Basic {encoded}"}

    def validate_user_context(self, access_token: str) -> dict[str, str]:
        """Verify that access_token is a valid OAuth 2.0 User Context token."""
        if not access_token:
            raise OAuthError("X_ACCESS_TOKEN is empty.")
        try:
            resp = self.session.get(
                X_USERS_ME_URL,
                headers={"Authorization": f"Bearer {access_token}"},
                timeout=self.timeout,
            )
        except requests.RequestException as exc:
            raise OAuthError(f"Network error validating X user context: {exc}") from exc

        if resp.status_code == 401:
            raise OAuthError("X_ACCESS_TOKEN is expired or invalid (401).")
        if resp.status_code >= 400:
            raise OAuthError(f"Failed to validate X user context (HTTP {resp.status_code}).")

        payload = resp.json().get("data", {})
        user_id = str(payload.get("id", ""))
        username = str(payload.get("username", ""))
        if not user_id:
            raise OAuthError("X /2/users/me did not return a user id.")
        logger.info("Authenticated X User Context verified (user_id=%s, username=@%s).", user_id, username)
        return {"id": user_id, "username": username}

    def refresh_access_token(self, current_refresh_token: str) -> OAuthTokenBundle:
        """Exchange refresh_token for a new access_token (handling refresh-token rotation)."""
        if not self.client_id:
            raise OAuthError("X_CLIENT_ID is required to refresh OAuth 2.0 tokens.")
        if not current_refresh_token:
            raise OAuthError("X_REFRESH_TOKEN is required to refresh OAuth 2.0 tokens.")

        data = {
            "grant_type": "refresh_token",
            "refresh_token": current_refresh_token,
            "client_id": self.client_id,
        }
        headers = {
            "Content-Type": "application/x-www-form-urlencoded",
            **self._basic_auth_header(),
        }

        try:
            resp = self.session.post(
                X_TOKEN_URL, data=data, headers=headers, timeout=self.timeout
            )
        except requests.RequestException as exc:
            raise OAuthError(f"Network error refreshing X OAuth 2.0 token: {exc}") from exc

        if resp.status_code >= 400:
            # Never log response body if it could echo sensitive fields; log status & error key only
            err_code = ""
            try:
                err_code = str(resp.json().get("error", ""))
            except ValueError:
                pass
            raise OAuthError(
                f"X OAuth 2.0 token refresh failed (HTTP {resp.status_code}, error={err_code!r})."
            )

        body = resp.json()
        new_access = str(body.get("access_token", "")).strip()
        if not new_access:
            raise OAuthError("X token refresh response did not include access_token.")

        returned_refresh = str(body.get("refresh_token", "")).strip()
        rotated = bool(returned_refresh and returned_refresh != current_refresh_token)
        final_refresh = returned_refresh or current_refresh_token

        logger.info("X OAuth 2.0 access token refreshed (refresh_token_rotated=%s).", rotated)
        return OAuthTokenBundle(
            access_token=new_access,
            refresh_token=final_refresh,
            token_type=str(body.get("token_type", "bearer")),
            expires_in=int(body.get("expires_in", 7200)),
            scope=str(body.get("scope", "")),
            rotated=rotated,
        )

    @staticmethod
    def check_granted_scopes(scope_str: str, require_media: bool = False) -> list[str]:
        """Return a list of missing required scopes, or empty list if all are present."""
        if not scope_str.strip():
            return []
        granted = set(scope_str.split())
        required = list(REQUIRED_SCOPES)
        if require_media:
            required.append(MEDIA_SCOPE)
        return [s for s in required if s not in granted]
