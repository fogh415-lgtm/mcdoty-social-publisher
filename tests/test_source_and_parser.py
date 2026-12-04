"""Tests for source reader, scan block extraction, validation, and privacy filtering."""

import json
import unittest
from datetime import date
from unittest.mock import MagicMock

from src.data_validator import DataValidationError, parse_and_validate_scan_block
from src.source_reader import (
    GitHubSourceReader,
    SourceOutputUnavailableError,
    SourceRunFailedError,
    extract_latest_scan_block,
    extract_scan_block_for_date,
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

    def test_only_todays_changes_included_and_yesterday_excluded(self):
        # 2026-12-03 05:00 UTC = 2026-12-03 00:00 EST (today)
        # 2026-12-02 05:00 UTC = 2026-12-02 00:00 EST (yesterday)
        history = """## Scan Run: 2026-12-03 05:00 UTC
- **Scan Date:** `2026-12-02 to 2026-12-03`
- **Identity Changes Detected:** 1

  - **DOT:** `111111` | **Name:** TODAY CARRIER LLC | **State:** NY
    - `PHONE`: `111` -> `222`

---

## Scan Run: 2026-12-02 05:00 UTC
- **Scan Date:** `2026-12-01 to 2026-12-02`
- **Identity Changes Detected:** 1

  - **DOT:** `999999` | **Name:** YESTERDAY CARRIER LLC | **State:** TX
    - `PHONE`: `333` -> `444`

---
"""
        today_block = extract_scan_block_for_date(
            history, target_date=date(2026, 12, 3), timezone_name="America/New_York"
        )
        parsed = parse_and_validate_scan_block(today_block)
        self.assertEqual(len(parsed.companies), 1)
        self.assertEqual(parsed.companies[0].dot_number, "111111")
        self.assertNotIn("YESTERDAY CARRIER LLC", today_block)

    def test_missing_or_ambiguous_scan_date_stops_safely(self):
        with self.assertRaises(SourceOutputUnavailableError):
            extract_scan_block_for_date(
                SYNTHETIC_SCAN_HISTORY,
                target_date=date(2026, 12, 10),
                timezone_name="America/New_York",
            )

        ambiguous_history = """## Scan Run: 2026-12-03 06:00 UTC
- **Scan Date:** `2026-12-03`
- **Identity Changes Detected:** 0

---

## Scan Run: 2026-12-03 08:00 UTC
- **Scan Date:** `2026-12-03`
- **Identity Changes Detected:** 0

---
"""
        with self.assertRaises(SourceOutputUnavailableError):
            extract_scan_block_for_date(
                ambiguous_history,
                target_date=date(2026, 12, 3),
                timezone_name="America/New_York",
            )

    def test_fetch_latest_scan_output_from_exact_commit(self):
        session = MagicMock()
        runs_resp = MagicMock(status_code=200)
        runs_resp.json.return_value = {
            "workflow_runs": [
                {
                    "id": 47255348604,
                    "name": "Dotio Daily FMCSA Scan",
                    "conclusion": "success",
                    "created_at": "2026-12-04T02:55:57Z",
                    "updated_at": "2026-12-04T02:58:14Z",
                    "html_url": "https://github.com/fogh415-lgtm/app-scraper/actions/runs/47255348604",
                }
            ]
        }
        commits_resp = MagicMock(status_code=200)
        commits_resp.json.return_value = [
            {
                "sha": "00b9d367a84bb95114596a5693d1748d8b8f0443",
                "commit": {"committer": {"date": "2026-12-04T02:58:10Z"}},
            }
        ]
        tree_resp = MagicMock(status_code=200)
        tree_resp.json.return_value = {
            "tree": [{"type": "blob", "path": "logs/scan_history.md", "sha": "blob123"}]
        }
        import base64

        md = """## Scan Run: 2026-12-04 02:56 UTC
- **Scan Date:** `2026-11-30 to 2026-12-04`
- **Identity Changes Detected:** 0 -- No threats found
"""
        blob_resp = MagicMock(status_code=200)
        blob_resp.json.return_value = {
            "encoding": "base64",
            "content": base64.b64encode(md.encode("utf-8")).decode("ascii"),
        }
        session.get.side_effect = [runs_resp, commits_resp, tree_resp, blob_resp]

        reader = GitHubSourceReader("fogh415-lgtm/app-scraper", session=session)
        meta, block = reader.fetch_latest_scan_output(
            target_date=date(2026, 12, 3), timezone_name="America/New_York"
        )
        self.assertEqual(meta.run_id, 47255348604)
        self.assertEqual(meta.commit_sha, "00b9d367a84bb95114596a5693d1748d8b8f0443")
        self.assertIn("2026-12-04 02:56 UTC", block)

    def test_missing_matching_commit_raises(self):
        session = MagicMock()
        commits_resp = MagicMock(status_code=200)
        commits_resp.json.return_value = [
            {
                "sha": "old_commit_yesterday",
                "commit": {"committer": {"date": "2026-12-03T00:04:02Z"}},
            }
        ]
        session.get.return_value = commits_resp
        reader = GitHubSourceReader("fogh415-lgtm/app-scraper", session=session)
        run = {
            "id": 47255348604,
            "created_at": "2026-12-04T02:55:57Z",
            "updated_at": "2026-12-04T02:58:14Z",
        }
        with self.assertRaises(SourceOutputUnavailableError):
            reader.get_matching_log_commit(run)

    def test_utc_to_new_york_date_boundary_est_and_edt(self):
        # Winter (EST, UTC-5): 2026-12-04 02:56 UTC == 2026-12-03 21:56 EST
        est_history = """## Scan Run: 2026-12-04 02:56 UTC
- **Scan Date:** `2026-11-30 to 2026-12-04`
- **Identity Changes Detected:** 0 -- No threats found
"""
        block_est = extract_scan_block_for_date(
            est_history, target_date=date(2026, 12, 3), timezone_name="America/New_York"
        )
        self.assertIn("2026-12-04 02:56 UTC", block_est)
        with self.assertRaises(SourceOutputUnavailableError):
            extract_scan_block_for_date(
                est_history, target_date=date(2026, 12, 4), timezone_name="America/New_York"
            )

        # Summer (EDT, UTC-4): 2026-07-04 02:30 UTC == 2026-07-03 22:30 EDT
        edt_history = """## Scan Run: 2026-07-04 02:30 UTC
- **Scan Date:** `2026-06-30 to 2026-07-04`
- **Identity Changes Detected:** 0 -- No threats found
"""
        block_edt = extract_scan_block_for_date(
            edt_history, target_date=date(2026, 7, 3), timezone_name="America/New_York"
        )
        self.assertIn("2026-07-04 02:30 UTC", block_edt)


if __name__ == "__main__":
    unittest.main()
