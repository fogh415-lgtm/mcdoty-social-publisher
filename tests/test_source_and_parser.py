"""Tests for source reader, scan block extraction, validation, and privacy filtering."""

import json
import unittest
from unittest.mock import MagicMock

from src.data_validator import DataValidationError, parse_and_validate_scan_block
from src.source_reader import (
    GitHubSourceReader,
    SourceRunFailedError,
    extract_latest_scan_block,
)

# Synthetic fixture modeled after app-scraper logs/scan_history.md
SYNTHETIC_SCAN_HISTORY = """## Scan Run: 2026-12-03 00:00 UTC
- **Scan Date:** `2026-11-29 to 2026-12-03`
- **API Endpoint:** `https://example.invalid/resource.json`
- **HTTP Status:** `200`
- **Carriers Fetched from FMCSA:** 2,986
- **New Carriers Added:** 2,311
- **Clean Updates (No Changes):** 582
- **Skipped (Empty DOT#):** 0
- **Errors:** 0

- **Identity Changes Detected:** 2

  - **DOT:** `168899` | **Name:** SYNTHETIC OIL TRANSPORT LLC | **State:** MI
    - `EMAIL_ADDRESS`: `SECRET_OLD@EXAMPLE.COM` -> `secret_new@example.com`
    - `CELL_PHONE`: `9065550101` -> `9065550199`

  - **DOT:** `172887` | **Name:** SYNTHETIC MOVING CO | **State:** IL
    - `LEGAL_NAME`: `SYNTHETIC MOVING CO` -> `SYNTHETIC MOVING COMPANY`

---

## Scan Run: 2026-12-01 18:49 UTC
- **Scan Date:** `2026-11-27 to 2026-12-01`
- **Identity Changes Detected:** 0 -- No threats found

---
"""


class TestSourceAndParser(unittest.TestCase):
    def test_extract_latest_scan_block(self):
        block = extract_latest_scan_block(SYNTHETIC_SCAN_HISTORY)
        self.assertTrue(block.startswith("## Scan Run: 2026-12-03 00:00 UTC"))
        self.assertNotIn("2026-12-01 18:49 UTC", block)

    def test_privacy_values_are_stripped(self):
        block = extract_latest_scan_block(SYNTHETIC_SCAN_HISTORY)
        parsed = parse_and_validate_scan_block(block)
        self.assertEqual(len(parsed.companies), 2)
        serialized = json.dumps(
            [
                {
                    "dot": c.dot_number,
                    "name": c.company_name,
                    "state": c.state,
                    "fields": c.changed_fields,
                }
                for c in parsed.companies
            ]
        )
        self.assertNotIn("SECRET_OLD@EXAMPLE.COM", serialized)
        self.assertNotIn("secret_new@example.com", serialized)
        self.assertNotIn("9065550101", serialized)
        self.assertNotIn("9065550199", serialized)

    def test_empty_report_parses_cleanly(self):
        empty_block = """## Scan Run: 2026-12-02 02:00 UTC
- **Scan Date:** `2026-11-28 to 2026-12-02`
- **Carriers Fetched from FMCSA:** 100
- **Identity Changes Detected:** 0 -- No threats found
"""
        parsed = parse_and_validate_scan_block(empty_block)
        self.assertEqual(parsed.reported_identity_changes, 0)
        self.assertEqual(len(parsed.companies), 0)

    def test_malformed_company_is_rejected(self):
        bad_block = """## Scan Run: 2026-12-03 00:00 UTC
- **Scan Date:** `2026-11-29 to 2026-12-03`
- **Identity Changes Detected:** 1

  - **DOT:** `NOT_A_NUMBER` | **Name:** BAD CO | **State:** TX
    - `PHONE`: `111` -> `222`
"""
        with self.assertRaises(DataValidationError):
            parse_and_validate_scan_block(bad_block)

    def test_failed_scheduled_run_raises(self):
        session = MagicMock()
        resp = MagicMock()
        resp.status_code = 200
        resp.json.return_value = {
            "workflow_runs": [
                {
                    "id": 999,
                    "name": "Dotio Daily FMCSA Scan",
                    "conclusion": "failure",
                    "created_at": "2026-12-03T02:00:00Z",
                    "updated_at": "2026-12-03T02:05:00Z",
                }
            ]
        }
        session.get.return_value = resp
        reader = GitHubSourceReader("fogh415-lgtm/app-scraper", session=session)
        with self.assertRaises(SourceRunFailedError):
            reader.get_latest_successful_scheduled_run()


if __name__ == "__main__":
    unittest.main()
