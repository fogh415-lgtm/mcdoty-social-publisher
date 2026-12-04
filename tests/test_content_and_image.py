"""Tests for X post length counting, thread splitting, and fixed static image validation."""

import unittest
from datetime import datetime, timezone
from pathlib import Path

from src.change_analyzer import analyze_scan_changes
from src.content_generator import calculate_x_weighted_length, generate_x_posts
from src.data_validator import ParsedScanRun, RawCompanyChange
from src.report_builder import build_daily_report
from src.source_reader import SourceRunMetadata
from src.x_client import validate_image_file


class TestContentAndImage(unittest.TestCase):
    def _build_report(self, count: int):
        companies = tuple(
            RawCompanyChange(
                dot_number=str(300000 + i),
                company_name=f"SYNTHETIC FREIGHT LINE {i} LLC",
                state="OH",
                changed_fields=("PHONE", "EMAIL_ADDRESS") if i % 2 == 0 else ("LEGAL_NAME",),
            )
            for i in range(1, count + 1)
        )
        parsed = ParsedScanRun(
            run_timestamp_utc=datetime(2026, 12, 3, 15, 0, tzinfo=timezone.utc),
            scan_date_range="2026-11-29 to 2026-12-03",
            carriers_fetched=1200,
            new_carriers=800,
            clean_updates=380,
            skipped=0,
            errors=0,
            reported_identity_changes=count,
            companies=companies,
        )
        analyzed = analyze_scan_changes(parsed)
        meta = SourceRunMetadata(
            repository="fogh415-lgtm/app-scraper",
            run_id=12345,
            workflow_name="Dotio Daily FMCSA Scan",
            run_created_at="2026-12-03T15:00:00Z",
            run_updated_at="2026-12-03T15:03:00Z",
            run_url="https://github.com/fogh415-lgtm/app-scraper/actions/runs/12345",
            commit_sha="deadbeef1234",
            commit_date="2026-12-03T15:03:00Z",
            log_path="logs/scan_history.md",
        )
        return build_daily_report(
            brand_name="MCdoty",
            brand_website="https://mcdoty.com",
            report_timezone="America/New_York",
            source_metadata=meta,
            parsed_run=parsed,
            analyzed=analyzed,
        )

    def test_url_weighted_length(self):
        # https://mcdoty.com is 18 chars raw, but 23 weighted chars on X
        self.assertEqual(calculate_x_weighted_length("https://mcdoty.com"), 23)
        self.assertEqual(calculate_x_weighted_length("Visit https://mcdoty.com"), 6 + 23)

    def test_single_thread_combines_multiple_companies_with_opening_and_conclusion(self):
        report = self._build_report(12)
        thread = generate_x_posts(report)
        self.assertTrue(thread.is_thread)
        self.assertGreaterEqual(len(thread.posts), 3)
        self.assertTrue(thread.posts[0].startswith("1/"))
        self.assertIn("12 affected companies", thread.posts[0])
        self.assertIn("https://mcdoty.com", thread.posts[-1])
        self.assertIn("#MCdoty", thread.posts[-1])
        for length in thread.weighted_lengths:
            self.assertLessEqual(length, 280)

        joined_details = "\n".join(thread.posts[1:-1])
        for i in range(1, 13):
            self.assertIn(f"DOT {300000 + i}", joined_details)

        joined_all = "\n".join(thread.posts)
        self.assertNotIn("fraud", joined_all.lower())
        self.assertNotIn("scam", joined_all.lower())

    def test_empty_daily_data_produces_no_thread(self):
        report = self._build_report(0)
        with self.assertRaises(ValueError):
            generate_x_posts(report)

    def test_fixed_static_image_exists_and_is_valid_png(self):
        asset = Path("assets/dotio-breaking-news.png")
        self.assertTrue(asset.is_file())
        mime = validate_image_file(asset)
        self.assertEqual(mime, "image/png")


if __name__ == "__main__":
    unittest.main()
