"""Builds validated, deterministic DailyReport objects from analyzed changes."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

from .change_analyzer import AnalyzedChanges
from .data_validator import ParsedScanRun
from .source_reader import SourceRunMetadata


@dataclass(frozen=True)
class DailyReport:
    """Validated daily report ready for content/image generation and publishing."""

    brand_name: str
    brand_website: str
    report_date_iso: str
    report_date_display: str
    report_timezone: str
    source_metadata: SourceRunMetadata
    parsed_run: ParsedScanRun
    analyzed: AnalyzedChanges
    report_hash: str

    @property
    def is_empty(self) -> bool:
        return self.analyzed.is_empty


def compute_report_hash(
    source_metadata: SourceRunMetadata,
    report_date_iso: str,
    analyzed: AnalyzedChanges,
) -> str:
    """Compute a deterministic SHA-256 hash for duplicate publication protection."""
    payload = {
        "repository": source_metadata.repository,
        "run_id": source_metadata.run_id,
        "commit_sha": source_metadata.commit_sha,
        "report_date_iso": report_date_iso,
        "unique_companies_count": analyzed.unique_companies_count,
        "total_field_changes": analyzed.total_field_changes,
        "companies": [
            {
                "dot": c.dot_number,
                "categories": list(c.categories),
                "count": c.raw_field_change_count,
            }
            for c in analyzed.companies
        ],
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def build_daily_report(
    brand_name: str,
    brand_website: str,
    report_timezone: str,
    source_metadata: SourceRunMetadata,
    parsed_run: ParsedScanRun,
    analyzed: AnalyzedChanges,
    expected_date: date | None = None,
) -> DailyReport:
    """Assemble and validate a DailyReport using the configured reporting timezone."""
    tz = ZoneInfo(report_timezone)
    local_dt = parsed_run.run_timestamp_utc.astimezone(tz)
    report_date_iso = local_dt.strftime("%Y-%m-%d")
    report_date_display = f"{local_dt.strftime('%B')} {local_dt.day}, {local_dt.year}"

    if expected_date is not None and local_dt.date() != expected_date:
        raise ValueError(
            f"Scan date {report_date_iso} does not match expected date {expected_date.isoformat()}."
        )

    if source_metadata.run_updated_at:
        run_dt_str = source_metadata.run_updated_at.strip()
        if run_dt_str.endswith("Z"):
            run_dt_str = run_dt_str[:-1] + "+00:00"
        run_local_date = datetime.fromisoformat(run_dt_str).astimezone(tz).date()
        if run_local_date != local_dt.date():
            raise ValueError(
                f"Source run date {run_local_date.isoformat()} does not match scan block date {report_date_iso}."
            )

    if analyzed.unique_companies_count != len(analyzed.companies):
        raise ValueError("Inconsistent report statistics: unique_companies_count mismatch.")
    if analyzed.unique_companies_count > 0 and analyzed.total_field_changes <= 0:
        raise ValueError("Inconsistent report statistics: companies present with 0 field changes.")

    report_hash = compute_report_hash(source_metadata, report_date_iso, analyzed)

    return DailyReport(
        brand_name=brand_name,
        brand_website=brand_website,
        report_date_iso=report_date_iso,
        report_date_display=report_date_display,
        report_timezone=report_timezone,
        source_metadata=source_metadata,
        parsed_run=parsed_run,
        analyzed=analyzed,
        report_hash=report_hash,
    )
