"""Configuration loader and validation for MCdoty Social Publisher."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo


def _parse_bool(value: str | None, default: bool = False) -> bool:
    """Parse a boolean environment variable safely."""
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def load_dotenv_file(path: Path) -> None:
    """Load key=value pairs from a local .env file without overriding env vars."""
    if not path.is_file():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


@dataclass(frozen=True)
class PublisherConfig:
    """Immutable runtime configuration for MCdoty Social Publisher."""

    # X OAuth 2.0 User Context
    x_client_id: str
    x_client_secret: str
    x_access_token: str
    x_refresh_token: str

    # Publishing controls
    x_enabled: bool
    publish_mode: str  # "draft" or "live"

    # Source repository (strictly READ-ONLY)
    source_repository: str
    source_workflow_name: str
    source_log_path: str
    source_github_token: str

    # Publisher repository (for state & secret persistence)
    publisher_repository: str
    publisher_github_token: str

    # Reporting
    report_timezone: str
    report_language: str

    # Branding
    brand_name: str
    brand_website: str

    # Features & persistence
    generate_report_image: bool
    duplicate_protection: bool
    state_branch: str
    state_file_path: str
    output_dir: Path
    fixed_image_path: Path = Path("assets/dotio-breaking-news.png")

    @property
    def is_live_mode(self) -> bool:
        """Live publishing is permitted ONLY when both flags are explicitly enabled."""
        return self.publish_mode == "live" and self.x_enabled

    @property
    def tz(self) -> ZoneInfo:
        """Return the configured ZoneInfo object."""
        return ZoneInfo(self.report_timezone)

    @classmethod
    def from_env(cls, env_file: Path | None = None) -> "PublisherConfig":
        """Build configuration from environment variables (and optional .env file)."""
        if env_file is not None:
            load_dotenv_file(env_file)

        publish_mode = os.getenv("PUBLISH_MODE", "draft").strip().lower()
        if publish_mode not in {"draft", "live"}:
            raise ValueError(
                f"Invalid PUBLISH_MODE={publish_mode!r}; expected 'draft' or 'live'."
            )

        report_tz = os.getenv("REPORT_TIMEZONE", "America/New_York").strip()
        # Validate timezone eagerly
        ZoneInfo(report_tz)

        github_token = os.getenv("GITHUB_TOKEN", "").strip()
        source_token = os.getenv("SOURCE_GITHUB_TOKEN", "").strip() or github_token
        publisher_token = os.getenv("PUBLISHER_GITHUB_TOKEN", "").strip() or github_token

        return cls(
            x_client_id=os.getenv("X_CLIENT_ID", "").strip(),
            x_client_secret=os.getenv("X_CLIENT_SECRET", "").strip(),
            x_access_token=os.getenv("X_ACCESS_TOKEN", "").strip(),
            x_refresh_token=os.getenv("X_REFRESH_TOKEN", "").strip(),
            x_enabled=_parse_bool(os.getenv("X_ENABLED"), default=False),
            publish_mode=publish_mode,
            source_repository=os.getenv(
                "SOURCE_REPOSITORY", "fogh415-lgtm/app-scraper"
            ).strip(),
            source_workflow_name=os.getenv(
                "SOURCE_WORKFLOW_NAME", "Dotio Daily FMCSA Scan"
            ).strip(),
            source_log_path=os.getenv("SOURCE_LOG_PATH", "logs/scan_history.md").strip(),
            source_github_token=source_token,
            publisher_repository=os.getenv(
                "PUBLISHER_REPOSITORY", "fogh415-lgtm/mcdoty-social-publisher"
            ).strip(),
            publisher_github_token=publisher_token,
            report_timezone=report_tz,
            report_language=os.getenv("REPORT_LANGUAGE", "en").strip().lower(),
            brand_name=os.getenv("BRAND_NAME", "MCdoty").strip(),
            brand_website=os.getenv("BRAND_WEBSITE", "https://mcdoty.com").strip(),
            generate_report_image=_parse_bool(
                os.getenv("GENERATE_REPORT_IMAGE"), default=True
            ),
            duplicate_protection=_parse_bool(
                os.getenv("DUPLICATE_PROTECTION"), default=True
            ),
            state_branch=os.getenv("STATE_BRANCH", "publisher-state").strip(),
            state_file_path=os.getenv(
                "STATE_FILE_PATH", "state/publication_state.json"
            ).strip(),
            output_dir=Path(os.getenv("OUTPUT_DIR", "output").strip()),
            fixed_image_path=Path(
                os.getenv("FIXED_IMAGE_PATH", "assets/dotio-breaking-news.png").strip()
            ),
        )
