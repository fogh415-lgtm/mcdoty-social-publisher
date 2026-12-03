"""Main entry point for MCdoty Social Publisher."""

from __future__ import annotations

import logging
import sys
from datetime import date, datetime
from pathlib import Path

from .change_analyzer import analyze_scan_changes
from .config import PublisherConfig
from .content_generator import generate_x_posts
from .data_validator import DataValidationError, parse_and_validate_scan_block
from .image_generator import generate_report_image
from .publication_manager import publish_report, record_no_changes, save_draft_artifacts
from .report_builder import build_daily_report
from .source_reader import (
    GitHubSourceReader,
    SourceError,
    SourceRunFailedError,
)
from .state_manager import GitHubBranchStateBackend, LocalStateBackend
from .token_persistence import GitHubSecretPersistence

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-8s %(name)s -- %(message)s",
)
logger = logging.getLogger("mcdoty.publisher")


def run(env_file: Path | None = None, target_date: date | None = None) -> int:
    """Execute the daily MCdoty Social Publisher pipeline."""
    config = PublisherConfig.from_env(env_file=env_file)
    expected_date = target_date or datetime.now(config.tz).date()
    logger.info(
        "Starting MCdoty Social Publisher (mode=%s, x_enabled=%s, tz=%s, target_date=%s)",
        config.publish_mode,
        config.x_enabled,
        config.report_timezone,
        expected_date.isoformat(),
    )

    reader = GitHubSourceReader(
        repository=config.source_repository,
        workflow_name=config.source_workflow_name,
        log_path=config.source_log_path,
        token=config.source_github_token,
    )

    try:
        metadata, scan_block = reader.fetch_latest_scan_output(
            target_date=expected_date, timezone_name=config.report_timezone
        )
    except SourceRunFailedError as exc:
        logger.error("Source scraper run failed: %s", exc)
        return 1
    except SourceError as exc:
        logger.error("Could not retrieve source output: %s", exc)
        return 1

    try:
        parsed_run = parse_and_validate_scan_block(scan_block)
    except DataValidationError as exc:
        logger.error("Source data validation failed: %s", exc)
        return 1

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
        logger.error("Report date/consistency validation failed: %s", exc)
        return 1

    if config.publisher_github_token and config.is_live_mode:
        state_backend = GitHubBranchStateBackend(
            repository=config.publisher_repository,
            branch=config.state_branch,
            file_path=config.state_file_path,
            token=config.publisher_github_token,
        )
        token_persistence = GitHubSecretPersistence(
            publisher_repository=config.publisher_repository,
            github_token=config.publisher_github_token,
        )
    else:
        state_backend = LocalStateBackend(config.output_dir / "publication_state.json")
        token_persistence = None

    if report.is_empty:
        logger.info(
            "No changes detected for %s (run_id=%s). Recording no_changes and skipping thread generation.",
            report.report_date_iso,
            metadata.run_id,
        )
        record_no_changes(report, state_backend)
        return 0

    thread = generate_x_posts(report)
    image_path: Path | None = None
    if config.generate_report_image:
        image_path = generate_report_image(
            report, config.output_dir / "daily_report.png"
        )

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
