"""Tests for two-attempt scheduling, early exit, waiting_for_source, and pending_review."""

import os
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

from src.main import determine_attempt, run
from src.source_reader import SourceOutputUnavailableError, SourceRunMetadata
from src.state_manager import LocalStateBackend, PublicationRecord

VALID_SCAN_BLOCK = """## Scan Run: 2026-12-04 02:56 UTC
- **Scan Date:** `2026-11-30 to 2026-12-04`
- **Carriers Fetched from FMCSA:** 100
- **New Carriers Added:** 10
- **Clean Updates (No Changes):** 89
- **Skipped (Empty DOT#):** 0
- **Errors:** 0
- **Identity Changes Detected:** 1

  - **DOT:** `555123` | **Name:** TEST FREIGHT LLC | **State:** TX
    - `PHONE`: `1112223333` -> `4445556666`
"""


class TestPipelineAttempts(unittest.TestCase):
    def test_determine_attempt_from_schedule_and_clock(self):
        self.assertEqual(determine_attempt(publisher_schedule="30 2 * * *"), 1)
        self.assertEqual(determine_attempt(publisher_schedule="0 3 * * *"), 2)
        self.assertEqual(
            determine_attempt(now_utc=datetime(2026, 12, 4, 2, 31, tzinfo=timezone.utc)),
            1,
        )
        self.assertEqual(
            determine_attempt(now_utc=datetime(2026, 12, 4, 3, 1, tzinfo=timezone.utc)),
            2,
        )

    def test_attempt_1_unavailable_records_waiting_and_attempt_2_publishes(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            backend = LocalStateBackend(state_path)
            reader = MagicMock()
            reader.fetch_latest_scan_output.side_effect = SourceOutputUnavailableError(
                "Source not ready yet"
            )

            env = {
                "PUBLISH_MODE": "draft",
                "X_ENABLED": "false",
                "OUTPUT_DIR": tmp,
                "GENERATE_REPORT_IMAGE": "false",
                "DUPLICATE_PROTECTION": "true",
            }
            with patch.dict(os.environ, env, clear=False):
                rc1 = run(
                    target_date=date(2026, 12, 3),
                    attempt=1,
                    reader=reader,
                    state_backend=backend,
                )
            self.assertEqual(rc1, 0)
            records = backend.load().records
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0].status, "waiting_for_source")

            # Attempt 2: source becomes available
            meta = SourceRunMetadata(
                repository="fogh415-lgtm/app-scraper",
                run_id=47255348604,
                workflow_name="Dotio Daily FMCSA Scan",
                run_created_at="2026-12-04T02:55:57Z",
                run_updated_at="2026-12-04T02:58:14Z",
                run_url="https://example.invalid/run/47255348604",
                commit_sha="00b9d367a84bb95114596a5693d1748d8b8f0443",
                commit_date="2026-12-04T02:58:10Z",
                log_path="logs/scan_history.md",
            )
            reader.fetch_latest_scan_output.side_effect = None
            reader.fetch_latest_scan_output.return_value = (meta, VALID_SCAN_BLOCK)

            with patch.dict(os.environ, env, clear=False):
                rc2 = run(
                    target_date=date(2026, 12, 3),
                    attempt=2,
                    reader=reader,
                    state_backend=backend,
                )
            self.assertEqual(rc2, 0)
            self.assertTrue((Path(tmp) / "posts.json").is_file())

    def test_attempt_2_still_unavailable_records_pending_review(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            backend = LocalStateBackend(state_path)
            reader = MagicMock()
            reader.fetch_latest_scan_output.side_effect = SourceOutputUnavailableError(
                "Still unavailable"
            )
            env = {
                "PUBLISH_MODE": "draft",
                "X_ENABLED": "false",
                "OUTPUT_DIR": tmp,
                "DUPLICATE_PROTECTION": "true",
            }
            with patch.dict(os.environ, env, clear=False):
                rc = run(
                    target_date=date(2026, 12, 3),
                    attempt=2,
                    reader=reader,
                    state_backend=backend,
                )
            self.assertEqual(rc, 0)
            records = backend.load().records
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0].status, "pending_review")

    def test_second_attempt_exits_immediately_when_already_published(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            backend = LocalStateBackend(state_path)
            store = backend.load()
            store.upsert(
                PublicationRecord(
                    report_date="2026-12-03",
                    source_run_id=47255348604,
                    source_commit_sha="00b9d367a8",
                    report_hash="abc123",
                    status="published",
                    main_post_id="tweet_123",
                )
            )
            backend.save(store)

            reader = MagicMock()
            env = {
                "PUBLISH_MODE": "live",
                "X_ENABLED": "true",
                "OUTPUT_DIR": tmp,
                "DUPLICATE_PROTECTION": "true",
            }
            with patch.dict(os.environ, env, clear=False):
                rc = run(
                    target_date=date(2026, 12, 3),
                    attempt=2,
                    reader=reader,
                    state_backend=backend,
                )
            self.assertEqual(rc, 0)
            reader.fetch_latest_scan_output.assert_not_called()


if __name__ == "__main__":
    unittest.main()
