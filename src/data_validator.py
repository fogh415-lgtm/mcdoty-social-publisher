"""Parser and validator for app-scraper scan_history.md blocks.

PRIVACY GUARANTEE:
  Old and new values of changed fields (e.g. phone numbers, email addresses)
  are NEVER retained in parsed output structures or logged. Only the field
  name (e.g. EMAIL_ADDRESS, PHONE) is extracted.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import datetime, timezone

logger = logging.getLogger(__name__)


class DataValidationError(Exception):
    """Raised when source scan data is malformed or fails integrity checks."""


@dataclass(frozen=True)
class RawCompanyChange:
    """Validated company record containing ONLY non-sensitive identifiers and field names."""

    dot_number: str
    company_name: str
    state: str
    changed_fields: tuple[str, ...]


@dataclass(frozen=True)
class ParsedScanRun:
    """Structured representation of a single Scan Run block."""

    run_timestamp_utc: datetime
    scan_date_range: str
    carriers_fetched: int
    new_carriers: int
    clean_updates: int
    skipped: int
    errors: int
    reported_identity_changes: int
    companies: tuple[RawCompanyChange, ...]


_HEADER_RE = re.compile(r"^##\s+Scan Run:\s*(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2})\s+UTC\s*$")
_SCAN_DATE_RE = re.compile(r"^-\s+\*\*Scan Date:\*\*\s*`([^`]+)`")
_INT_METRIC_PATTERNS: dict[str, re.Pattern[str]] = {
    "carriers_fetched": re.compile(r"^-\s+\*\*Carriers Fetched from FMCSA:\*\*\s*([\d,]+)"),
    "new_carriers": re.compile(r"^-\s+\*\*New Carriers Added:\*\*\s*([\d,]+)"),
    "clean_updates": re.compile(r"^-\s+\*\*Clean Updates \(No Changes\):\*\*\s*([\d,]+)"),
    "skipped": re.compile(r"^-\s+\*\*Skipped \(Empty DOT#\):\*\*\s*([\d,]+)"),
    "errors": re.compile(r"^-\s+\*\*Errors:\*\*\s*([\d,]+)"),
    "reported_identity_changes": re.compile(
        r"^-\s+\*\*Identity Changes Detected:\*\*\s*([\d,]+)"
    ),
}
_COMPANY_RE = re.compile(
    r"^\s*-\s+\*\*DOT:\*\*\s*`([^`]*)`\s*\|\s*\*\*Name:\*\*\s*(.*?)\s*\|\s*\*\*State:\*\*\s*(.*?)\s*$"
)
# Matches `    - `FIELD`: `old` -> `new`` — captures ONLY `FIELD` and discards old/new values.
_FIELD_CHANGE_RE = re.compile(r"^\s*-\s+`([A-Za-z0-9_]+)`\s*:\s*`.*`$")


def parse_and_validate_scan_block(block_text: str) -> ParsedScanRun:
    """Parse and validate a single `## Scan Run:` markdown block."""
    if not block_text or not block_text.strip():
        raise DataValidationError("Scan block is empty.")

    lines = block_text.splitlines()
    run_timestamp_utc: datetime | None = None
    scan_date_range = ""
    metrics: dict[str, int] = {
        "carriers_fetched": 0,
        "new_carriers": 0,
        "clean_updates": 0,
        "skipped": 0,
        "errors": 0,
        "reported_identity_changes": 0,
    }

    companies: list[RawCompanyChange] = []
    current_dot: str | None = None
    current_name: str = ""
    current_state: str = ""
    current_fields: list[str] = []
    rejected_count = 0

    def _flush_company() -> None:
        nonlocal current_dot, current_name, current_state, current_fields, rejected_count
        if current_dot is None:
            return
        dot_clean = current_dot.strip()
        name_clean = " ".join(current_name.split()).strip()
        state_clean = current_state.strip().upper()

        if not dot_clean.isdigit() or not name_clean or not current_fields:
            rejected_count += 1
            logger.warning(
                "Rejected malformed company record (dot_valid=%s, has_name=%s, field_count=%d)",
                dot_clean.isdigit(),
                bool(name_clean),
                len(current_fields),
            )
        else:
            companies.append(
                RawCompanyChange(
                    dot_number=dot_clean,
                    company_name=name_clean,
                    state=state_clean,
                    changed_fields=tuple(current_fields),
                )
            )
        current_dot = None
        current_name = ""
        current_state = ""
        current_fields = []

    for raw_line in lines:
        line = raw_line.rstrip()
        if run_timestamp_utc is None:
            m_hdr = _HEADER_RE.match(line.strip())
            if m_hdr:
                run_timestamp_utc = datetime.strptime(
                    m_hdr.group(1), "%Y-%m-%d %H:%M"
                ).replace(tzinfo=timezone.utc)
                continue

        m_sd = _SCAN_DATE_RE.match(line.strip())
        if m_sd:
            scan_date_range = m_sd.group(1).strip()
            continue

        matched_metric = False
        for key, pat in _INT_METRIC_PATTERNS.items():
            m_met = pat.match(line.strip())
            if m_met:
                metrics[key] = int(m_met.group(1).replace(",", ""))
                matched_metric = True
                break
        if matched_metric:
            continue

        m_comp = _COMPANY_RE.match(line)
        if m_comp:
            _flush_company()
            current_dot = m_comp.group(1)
            current_name = m_comp.group(2)
            current_state = m_comp.group(3)
            continue

        m_fld = _FIELD_CHANGE_RE.match(line)
        if m_fld and current_dot is not None:
            field_name = m_fld.group(1).strip().upper()
            if field_name:
                current_fields.append(field_name)
            continue

    _flush_company()

    if run_timestamp_utc is None:
        raise DataValidationError("Missing or invalid '## Scan Run:' timestamp header.")

    if not scan_date_range:
        raise DataValidationError("Missing '- **Scan Date:**' metadata in scan block.")

    if metrics["reported_identity_changes"] > 0 and not companies:
        raise DataValidationError(
            f"Scan block reported {metrics['reported_identity_changes']} identity changes, "
            "but zero valid company records were parsed."
        )

    if rejected_count:
        logger.info("Skipped %d invalid/incomplete company record(s).", rejected_count)

    return ParsedScanRun(
        run_timestamp_utc=run_timestamp_utc,
        scan_date_range=scan_date_range,
        carriers_fetched=metrics["carriers_fetched"],
        new_carriers=metrics["new_carriers"],
        clean_updates=metrics["clean_updates"],
        skipped=metrics["skipped"],
        errors=metrics["errors"],
        reported_identity_changes=metrics["reported_identity_changes"],
        companies=tuple(companies),
    )
