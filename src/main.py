"""Main entry point for MCdoty Social Publisher."""

from __future__ import annotations

import logging
import os
import sys
from datetime import date, datetime, timezone
from pathlib import Path

from .change_analyzer import analyze_scan_changes
from .config import PublisherConfig
from .content_generator import generate_x_posts
from .data_validator import DataValidationError, parse_and_validate_scan_block
from .publication_manager import (
    publish_report,
    record_no_changes,
    record_source_status,
    save_draft_artifacts,
)
from .report_builder import build_daily_report
from .source_reader import (
    GitHubSourceReader,
    SourceError,
    SourceRunFailedError,
)
from .state_manager import GitHubBranchStateBackend, LocalStateBackend
from .token_persistence import GitHubSecretPersistence
from .x_client import XMediaUploadError, validate_image_file

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-8s %(name)s -- %(message)s",
)
logger = logging.getLogger("mcdoty.publisher")


def determine_attempt(
    publisher_schedule: str = "",
    now_utc: datetime | None = None,
    explicit_attempt: str = "",
) -> int:
    """Return 1 for the 02:30 UTC first attempt, or 2 for the 03:00 UTC final attempt."""
    cleaned_explicit = explicit_attempt.strip()
    if cleaned_explicit in {"1", "2"}:
        return int(cleaned_explicit)

    schedule = publisher_schedule.strip()
    if schedule == "30 2 * * *":
        return 1
    if schedule == "0 3 * * *":
        return 2

    current_utc = now_utc or datetime.now(timezone.utc)
    if current_utc.hour == 2 and current_utc.minute < 50:
        return 1
    return 2


def run(
    env_file: Path | None = None,
    target_date: date | None = None,
    attempt: int | None = None,
    reader: GitHubSourceReader | None = None,
    state_backend: GitHubBranchStateBackend | LocalStateBackend | None = None,
) -> int:
    """Execute the daily MCdoty Social Publisher pipeline."""
    config = PublisherConfig.from_env(env_file=env_file)
    expected_date = target_date or datetime.now(config.tz).date()
    effective_attempt = attempt or determine_attempt(
        publisher_schedule=os.getenv("PUBLISHER_SCHEDULE", ""),
        explicit_attempt=os.getenv("PUBLISHER_ATTEMPT", ""),
    )
    logger.info(
        "Starting MCdoty Social Publisher (mode=%s, x_enabled=%s, tz=%s, target_date=%s, attempt=%d)",
        config.publish_mode,
        config.x_enabled,
        config.report_timezone,
        expected_date.isoformat(),
        effective_attempt,
    )

    if state_backend is None:
        if config.publisher_github_token and config.is_live_mode:
            state_backend = GitHubBranchStateBackend(
                repository=config.publisher_repository,
                branch=config.state_branch,
                file_path=config.state_file_path,
                token=config.publisher_github_token,
            )
        else:
            state_backend = LocalStateBackend(config.output_dir / "publication_state.json")

    token_persistence = (
        GitHubSecretPersistence(
            publisher_repository=config.publisher_repository,
            github_token=config.publisher_github_token,
        )
        if config.publisher_github_token and config.is_live_mode
        else None
    )

    if config.duplicate_protection:
        existing = state_backend.load().find_existing_for_date(expected_date.isoformat())
        if existing is not None:
            logger.info(
                "Today's scan (%s) is already processed (status=%s, main_post_id=%s). Exiting immediately.",
                expected_date.isoformat(),
                existing.status,
                existing.main_post_id,
            )
            return 0

    source_reader = reader or GitHubSourceReader(
        repository=config.source_repository,
        workflow_name=config.source_workflow_name,
        log_path=config.source_log_path,
        token=config.source_github_token,
    )

    def _handle_source_not_ready(reason: str) -> int:
        status = "waiting_for_source" if effective_attempt == 1 else "pending_review"
        logger.warning("%s Recording status=%s (attempt=%d).", reason, status, effective_attempt)
        record_source_status(expected_date.isoformat(), status, state_backend)
        return 0

    try:
        metadata, scan_block = source_reader.fetch_latest_scan_output(
            target_date=expected_date, timezone_name=config.report_timezone
        )
    except SourceRunFailedError as exc:
        return _handle_source_not_ready(f"Source scraper run failed: {exc}")
    except SourceError as exc:
        return _handle_source_not_ready(f"Could not retrieve source output: {exc}")

    try:
        parsed_run = parse_and_validate_scan_block(scan_block)
    except DataValidationError as exc:
        return _handle_source_not_ready(f"Source data validation failed: {exc}")

    analyzed = analyze_scan_changes(parsed_run)
    try:
        report = build_daily_report(
            brand_name=config.brand_name,
            brand_website=config.brand_website,
            report_timezone=config.report_timezone,
            source_metadata=metadata,
            parsed_run=parsed_run,
            analyzed=analyzed,
            expected_date=expected_date,
        )
    except ValueError as exc:
        return _handle_source_not_ready(f"Report date/consistency validation failed: {exc}")

    if report.is_empty:
        logger.info(
            "No changes detected for %s (run_id=%s). Recording no_changes and skipping thread generation.",
            report.report_date_iso,
            metadata.run_id,
        )
        record_no_changes(report, state_backend)
        return 0

    thread = generate_x_posts(report)
    image_path = config.fixed_image_path
    try:
        validate_image_file(image_path)
    except XMediaUploadError as exc:
        logger.error("Fixed image validation failed: %s", exc)
        return 1

    artifacts = save_draft_artifacts(config.output_dir, report, thread, image_path)
    logger.info("Draft artifacts written: %s", artifacts)

    record = publish_report(
        config=config,
        report=report,
        thread=thread,
        image_path=image_path,
        state_backend=state_backend,
        token_persistence=token_persistence,
    )
    if record is not None:
        logger.info("Publication result: status=%s main_post_id=%s", record.status, record.main_post_id)

    return 0


if __name__ == "__main__":
    sys.exit(run(Path(".env") if Path(".env").is_file() else None))
