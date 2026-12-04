"""Orchestrates draft generation, duplicate checks, token refresh, and X live publishing."""

from __future__ import annotations

import json
import logging
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol

from .config import PublisherConfig
from .content_generator import GeneratedThread
from .oauth_manager import OAuthError, XOAuth2Manager
from .report_builder import DailyReport
from .state_manager import PublicationRecord, PublicationStateStore
from .token_persistence import GitHubSecretPersistence
from .x_client import XClient, XMediaUploadError, validate_image_file

logger = logging.getLogger(__name__)


class StateBackend(Protocol):
    def load(self) -> PublicationStateStore: ...
    def save(self, store: PublicationStateStore) -> None: ...


def save_draft_artifacts(
    output_dir: Path,
    report: DailyReport,
    thread: GeneratedThread,
    image_path: Path | None,
) -> dict[str, str]:
    """Write privacy-safe draft outputs to output_dir and return file paths."""
    output_dir.mkdir(parents=True, exist_ok=True)

    report_json_path = output_dir / "report.json"
    posts_json_path = output_dir / "posts.json"
    summary_md_path = output_dir / "summary.md"

    report_payload = {
        "brand_name": report.brand_name,
        "brand_website": report.brand_website,
        "report_date_iso": report.report_date_iso,
        "report_date_display": report.report_date_display,
        "report_timezone": report.report_timezone,
        "report_hash": report.report_hash,
        "source_metadata": asdict(report.source_metadata),
        "statistics": {
            "carriers_fetched": report.parsed_run.carriers_fetched,
            "unique_companies_count": report.analyzed.unique_companies_count,
            "total_field_changes": report.analyzed.total_field_changes,
            "changes_per_category": report.analyzed.changes_per_category,
            "companies_per_category": report.analyzed.companies_per_category,
        },
        "companies": [asdict(c) for c in report.analyzed.companies],
    }
    report_json_path.write_text(json.dumps(report_payload, indent=2), encoding="utf-8")

    posts_payload = {
        "is_thread": thread.is_thread,
        "post_count": len(thread.posts),
        "weighted_lengths": list(thread.weighted_lengths),
        "posts": list(thread.posts),
        "image_path": str(image_path) if image_path else None,
    }
    posts_json_path.write_text(json.dumps(posts_payload, indent=2), encoding="utf-8")

    summary_lines = [
        f"# {report.brand_name} Daily Report Draft — {report.report_date_display}",
        "",
        f"- **Source Run ID:** `{report.source_metadata.run_id}`",
        f"- **Source Commit:** `{report.source_metadata.commit_sha[:10]}`",
        f"- **Report Hash:** `{report.report_hash[:16]}...`",
        f"- **Affected Companies:** {report.analyzed.unique_companies_count}",
        f"- **Total Field Changes:** {report.analyzed.total_field_changes}",
        f"- **Thread Length:** {len(thread.posts)} post(s)",
        "",
        "## Generated Posts",
        "",
    ]
    for idx, (post, length) in enumerate(zip(thread.posts, thread.weighted_lengths), start=1):
        summary_lines.extend([f"### Post {idx}/{len(thread.posts)} ({length} weighted chars)", "", "```text", post, "```", ""])

    summary_md_path.write_text("\n".join(summary_lines), encoding="utf-8")

    return {
        "report_json": str(report_json_path),
        "posts_json": str(posts_json_path),
        "summary_md": str(summary_md_path),
        "image_png": str(image_path) if image_path else "",
    }


def record_no_changes(
    report: DailyReport,
    state_backend: StateBackend,
) -> PublicationRecord:
    """Record a validated empty scan as `no_changes` without generating or posting a thread."""
    store = state_backend.load()
    existing = store.find_existing(
        report_hash=report.report_hash,
        source_run_id=report.source_metadata.run_id,
        report_date=report.report_date_iso,
    )
    if existing is not None:
        return existing

    record = PublicationRecord(
        report_date=report.report_date_iso,
        source_run_id=report.source_metadata.run_id,
        source_commit_sha=report.source_metadata.commit_sha,
        report_hash=report.report_hash,
        status="no_changes",
        published_at=datetime.now(timezone.utc).isoformat(),
    )
    store.upsert(record)
    state_backend.save(store)
    logger.info("Recorded no_changes state for %s (run_id=%s).", report.report_date_iso, report.source_metadata.run_id)
    return record


def record_source_status(
    report_date: str,
    status: str,
    state_backend: StateBackend,
) -> PublicationRecord:
    """Record a non-publishing source readiness status (`waiting_for_source` or `pending_review`)."""
    store = state_backend.load()
    existing = store.find_existing_for_date(report_date)
    if existing is not None:
        return existing

    record = PublicationRecord(
        report_date=report_date,
        source_run_id=0,
        source_commit_sha="",
        report_hash="",
        status=status,
        published_at=datetime.now(timezone.utc).isoformat(),
    )
    store.upsert(record)
    state_backend.save(store)
    logger.info("Recorded %s state for %s.", status, report_date)
    return record


def publish_report(
    config: PublisherConfig,
    report: DailyReport,
    thread: GeneratedThread,
    image_path: Path | None,
    state_backend: StateBackend,
    oauth_manager: XOAuth2Manager | None = None,
    token_persistence: GitHubSecretPersistence | None = None,
    x_client: XClient | None = None,
) -> PublicationRecord | None:
    """Publish report to X ONLY when live mode is explicitly enabled and validations pass."""
    if not config.is_live_mode:
        logger.info("DRY_RUN / Draft mode active (PUBLISH_MODE=%s, X_ENABLED=%s). Skipping X publication.", config.publish_mode, config.x_enabled)
        return None

    resolved_image_path = image_path or config.fixed_image_path
    if resolved_image_path is None:
        raise XMediaUploadError("Fixed image path is required for live X publication.")
    validate_image_file(resolved_image_path)

    store = state_backend.load()
    if config.duplicate_protection:
        existing = store.find_existing(
            report_hash=report.report_hash,
            source_run_id=report.source_metadata.run_id,
            report_date=report.report_date_iso,
        )
        if existing is not None:
            logger.warning(
                "Duplicate protection triggered: report already has status=%s (main_post_id=%s). Skipping.",
                existing.status,
                existing.main_post_id,
            )
            return existing

    oauth = oauth_manager or XOAuth2Manager(
        client_id=config.x_client_id,
        client_secret=config.x_client_secret,
    )
    access_token = config.x_access_token
    refresh_token = config.x_refresh_token
    token_refreshed_at = ""

    try:
        oauth.validate_user_context(access_token)
    except OAuthError:
        logger.info("Access token validation failed; attempting OAuth 2.0 refresh.")
        bundle = oauth.refresh_access_token(refresh_token)
        access_token = bundle.access_token
        refresh_token = bundle.refresh_token
        token_refreshed_at = datetime.now(timezone.utc).isoformat()
        if token_persistence is not None:
            token_persistence.persist_tokens(access_token, refresh_token)
        elif bundle.rotated:
            raise OAuthError(
                "Refresh token rotated but no secure token persistence backend is configured."
            )
        oauth.validate_user_context(access_token)

    client = x_client or XClient(access_token=access_token)
    media_id = client.upload_image(resolved_image_path)
    media_ids: list[str] = [media_id]

    main_post_id = client.create_post(thread.posts[0], media_ids=media_ids)
    reply_ids: list[str] = []
    previous_id = main_post_id

    record = PublicationRecord(
        report_date=report.report_date_iso,
        source_run_id=report.source_metadata.run_id,
        source_commit_sha=report.source_metadata.commit_sha,
        report_hash=report.report_hash,
        status="partial" if thread.is_thread else "published",
        main_post_id=main_post_id,
        reply_post_ids=reply_ids,
        published_at=datetime.now(timezone.utc).isoformat(),
        token_refreshed_at=token_refreshed_at,
    )

    try:
        for reply_text in thread.posts[1:]:
            reply_id = client.create_post(reply_text, reply_to_id=previous_id)
            reply_ids.append(reply_id)
            previous_id = reply_id
        record.status = "published"
    finally:
        store.upsert(record)
        state_backend.save(store)

    return record
