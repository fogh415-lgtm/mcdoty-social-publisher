"""Secure persistence for rotated X OAuth 2.0 tokens via GitHub Actions Secrets."""

from __future__ import annotations

import base64
import logging

import requests

logger = logging.getLogger(__name__)


class TokenPersistenceError(Exception):
    """Raised when rotated OAuth credentials cannot be persisted securely."""


def _encrypt_github_secret(public_key_b64: str, secret_value: str) -> str:
    """Encrypt a secret value using the repository's NaCl public key."""
    try:
        from nacl import encoding, public
    except ImportError as exc:
        raise TokenPersistenceError(
            "PyNaCl is required to encrypt GitHub Actions secrets."
        ) from exc
    pub_key = public.PublicKey(public_key_b64.encode("utf-8"), encoding.Base64Encoder())
    sealed_box = public.SealedBox(pub_key)
    encrypted = sealed_box.encrypt(secret_value.encode("utf-8"))
    return base64.b64encode(encrypted).decode("utf-8")


class GitHubSecretPersistence:
    """Updates GitHub Actions Secrets exclusively in mcdoty-social-publisher."""

    BASE_URL = "https://api.github.com"

    def __init__(
        self,
        publisher_repository: str,
        github_token: str,
        session: requests.Session | None = None,
        timeout: int = 20,
    ) -> None:
        self.publisher_repository = publisher_repository
        self.github_token = github_token
        self.session = session or requests.Session()
        self.timeout = timeout

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.github_token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "mcdoty-social-publisher/1.0",
        }

    def update_secret(self, secret_name: str, secret_value: str) -> None:
        """Encrypt and store a secret in the publisher repository's Actions Secrets."""
        if not self.github_token:
            raise TokenPersistenceError(
                "PUBLISHER_GITHUB_TOKEN is required to persist rotated OAuth secrets."
            )
        if not secret_value:
            raise TokenPersistenceError(f"Refusing to store empty value for {secret_name}.")

        key_url = f"{self.BASE_URL}/repos/{self.publisher_repository}/actions/secrets/public-key"
        try:
            key_resp = self.session.get(key_url, headers=self._headers(), timeout=self.timeout)
        except requests.RequestException as exc:
            raise TokenPersistenceError(
                f"Network error fetching repository public key: {exc}"
            ) from exc

        if key_resp.status_code >= 400:
            raise TokenPersistenceError(
                f"Cannot read Actions public key for {self.publisher_repository} "
                f"(HTTP {key_resp.status_code}). Ensure token has Secrets: Write permission."
            )

        key_data = key_resp.json()
        key_id = key_data["key_id"]
        encrypted_b64 = _encrypt_github_secret(key_data["key"], secret_value)

        put_url = f"{self.BASE_URL}/repos/{self.publisher_repository}/actions/secrets/{secret_name}"
        try:
            put_resp = self.session.put(
                put_url,
                headers=self._headers(),
                json={"encrypted_value": encrypted_b64, "key_id": key_id},
                timeout=self.timeout,
            )
        except requests.RequestException as exc:
            raise TokenPersistenceError(
                f"Network error updating secret {secret_name}: {exc}"
            ) from exc

        if put_resp.status_code not in (201, 204):
            raise TokenPersistenceError(
                f"Failed to update secret {secret_name} (HTTP {put_resp.status_code})."
            )

        logger.info("Securely updated GitHub Actions secret %s.", secret_name)

    def persist_tokens(self, access_token: str, refresh_token: str) -> None:
        """Persist refreshed X_ACCESS_TOKEN and X_REFRESH_TOKEN securely."""
        self.update_secret("X_ACCESS_TOKEN", access_token)
        self.update_secret("X_REFRESH_TOKEN", refresh_token)
