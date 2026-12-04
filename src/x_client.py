"""Modular X API v2 client using OAuth 2.0 User Context."""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any

import requests

logger = logging.getLogger(__name__)

X_TWEETS_URL = "https://api.x.com/2/tweets"
X_MEDIA_UPLOAD_URL = "https://api.x.com/2/media/upload"
MAX_IMAGE_BYTES = 5 * 1024 * 1024  # 5 MB X API limit for static images


class XApiError(Exception):
    """Base exception for X API v2 failures."""


class XRateLimitError(XApiError):
    """Raised when X API rate limits are exhausted."""


class XMediaUploadError(XApiError):
    """Raised when X API v2 media upload fails."""


class XPostCreationError(XApiError):
    """Raised when X API v2 post creation fails."""


def validate_image_file(image_path: Path) -> str:
    """Validate that image_path exists, is non-empty, <= 5 MB, and has a supported image signature."""
    if not image_path.is_file():
        raise XMediaUploadError(f"Fixed image file not found: {image_path}")
    size = image_path.stat().st_size
    if size <= 0:
        raise XMediaUploadError(f"Fixed image file is empty: {image_path}")
    if size > MAX_IMAGE_BYTES:
        raise XMediaUploadError(
            f"Fixed image file exceeds 5 MB X upload limit ({size} bytes): {image_path}"
        )

    with image_path.open("rb") as fh:
        header = fh.read(12)

    if header.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if header.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if header.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if header[:4] == b"RIFF" and header[8:12] == b"WEBP":
        return "image/webp"

    raise XMediaUploadError(
        f"Unsupported or invalid image format for {image_path}; expected PNG, JPEG, GIF, or WEBP."
    )


class XClient:
    """X API v2 client supporting OAuth 2.0 User Context posts and media uploads."""

    def __init__(
        self,
        access_token: str,
        session: requests.Session | None = None,
        timeout: int = 30,
        max_retries: int = 2,
    ) -> None:
        self.access_token = access_token
        self.session = session or requests.Session()
        self.timeout = timeout
        self.max_retries = max_retries

    def _auth_headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.access_token}"}

    def upload_image(self, image_path: Path) -> str:
        """Upload a validated static image via X API v2 (`POST /2/media/upload`) and return media_id."""
        mime_type = validate_image_file(image_path)

        for attempt in range(self.max_retries + 1):
            try:
                with image_path.open("rb") as fh:
                    resp = self.session.post(
                        X_MEDIA_UPLOAD_URL,
                        headers=self._auth_headers(),
                        files={"media": (image_path.name, fh, mime_type)},
                        data={"media_category": "tweet_image"},
                        timeout=self.timeout,
                    )
            except requests.RequestException as exc:
                if attempt < self.max_retries:
                    time.sleep(2**attempt)
                    continue
                raise XMediaUploadError(f"Network error uploading media: {exc}") from exc

            if resp.status_code == 429:
                if attempt < self.max_retries:
                    wait_s = min(int(resp.headers.get("retry-after", "5")), 30)
                    time.sleep(wait_s)
                    continue
                raise XRateLimitError("Rate limited by X media upload endpoint (429).")

            if resp.status_code >= 500 and attempt < self.max_retries:
                time.sleep(2**attempt)
                continue

            if resp.status_code >= 400:
                raise XMediaUploadError(
                    f"X media upload failed (HTTP {resp.status_code})."
                )

            body = resp.json()
            media_id = str(
                body.get("data", {}).get("id")
                or body.get("media_id_string")
                or body.get("media_id")
                or ""
            ).strip()
            if not media_id:
                raise XMediaUploadError("X media upload response did not contain a media_id.")

            logger.info("Uploaded report image to X API v2 (media_id=%s).", media_id)
            return media_id

        raise XMediaUploadError("Exhausted retries uploading media to X.")

    def create_post(
        self,
        text: str,
        media_ids: list[str] | None = None,
        reply_to_id: str | None = None,
    ) -> str:
        """Create a post via `POST /2/tweets` and return the created post ID."""
        payload: dict[str, Any] = {"text": text}
        if media_ids:
            payload["media"] = {"media_ids": media_ids}
        if reply_to_id:
            payload["reply"] = {"in_reply_to_tweet_id": reply_to_id}

        headers = {
            **self._auth_headers(),
            "Content-Type": "application/json",
        }

        for attempt in range(self.max_retries + 1):
            try:
                resp = self.session.post(
                    X_TWEETS_URL,
                    headers=headers,
                    json=payload,
                    timeout=self.timeout,
                )
            except requests.RequestException as exc:
                raise XPostCreationError(f"Network error creating X post: {exc}") from exc

            if resp.status_code == 429:
                if attempt < self.max_retries:
                    wait_s = min(int(resp.headers.get("retry-after", "10")), 60)
                    time.sleep(wait_s)
                    continue
                raise XRateLimitError("Rate limited by X post creation endpoint (429).")

            if resp.status_code >= 500 and attempt < self.max_retries:
                time.sleep(2**attempt)
                continue

            if resp.status_code >= 400:
                raise XPostCreationError(
                    f"X post creation failed (HTTP {resp.status_code})."
                )

            data = resp.json().get("data", {})
            post_id = str(data.get("id", "")).strip()
            if not post_id:
                raise XPostCreationError("X post creation response missing post id.")

            logger.info("Created X post (post_id=%s).", post_id)
            return post_id

        raise XPostCreationError("Exhausted retries creating X post.")
