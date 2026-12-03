"""Tests for change normalization, USDOT grouping, statistics, and report builder."""

import unittest
from datetime import datetime, timezone

from src.change_analyzer import analyze_scan_changes
from src.data_validator import ParsedScanRun, RawCompanyChange
from src.report_builder import build_daily_report
from src.source_reader import SourceRunMetadata


class TestAnalyzerAndReport(unittest.TestCase):
    def _sample_metadata(self) -> SourceRunMetadata:
        return SourceRunMetadata(
            repository="fogh415-lgtm/app-scraper",
            run_id=46999558653,
            workflow_name="Dotio Daily FMCSA Scan",
            run_created_at="2026-12-03T00:00:03Z",
            run_updated_at="2026-12-03T00:04:06Z",
            run_url="https://github.com/fogh415-lgtm/app-scraper/actions/runs/46999558653",
            commit_sha="abc123def456",
            commit_date="2026-12-03T00:04:02Z",
            log_path="logs/scan_history.md",
        )

    def test_grouping_by_usdot_and_statistics(self):
        parsed = ParsedScanRun(
            run_timestamp_utc=datetime(2026, 12, 3, 5, 30, tzinfo=timezone.utc),
            scan_date_range="2026-11-29 to 2026-12-03",
            carriers_fetched=500,
            new_carriers=100,
            clean_updates=398,
            skipped=0,
            errors=0,
            reported_identity_changes=2,
            companies=(
                RawCompanyChange(
                    dot_number="100001",
                    company_name="SYNTHETIC CARRIER ONE LLC",
                    state="TX",
                    changed_fields=("PHONE", "CELL_PHONE", "EMAIL_ADDRESS"),
                ),
                RawCompanyChange(
                    dot_number="100001",
                    company_name="SYNTHETIC CARRIER ONE LLC",
                    state="TX",
                    changed_fields=("LEGAL_NAME",),
                ),
            ),
        )
        analyzed = analyze_scan_changes(parsed)
        self.assertEqual(analyzed.unique_companies_count, 1)
        self.assertEqual(analyzed.total_field_changes, 4)
        self.assertEqual(analyzed.changes_per_category["phone_number"], 2)
        self.assertEqual(analyzed.companies_per_category["phone_number"], 1)
        self.assertEqual(analyzed.changes_per_category["email_address"], 1)
        self.assertEqual(analyzed.changes_per_category["legal_name"], 1)

    def test_timezone_date_conversion(self):
        # 2026-12-03 00:00 UTC is 2026-12-02 19:00 EST (America/New_York)
        parsed = ParsedScanRun(
            run_timestamp_utc=datetime(2026, 12, 3, 0, 0, tzinfo=timezone.utc),
            scan_date_range="2026-11-29 to 2026-12-03",
            carriers_fetched=10,
            new_carriers=5,
            clean_updates=4,
            skipped=0,
            errors=0,
            reported_identity_changes=1,
            companies=(
                RawCompanyChange("200001", "SYNTHETIC TWO INC", "NY", ("PHONE",)),
            ),
        )
        analyzed = analyze_scan_changes(parsed)
        report = build_daily_report(
            brand_name="MCdoty",
            brand_website="https://mcdoty.com",
            report_timezone="America/New_York",
            source_metadata=self._sample_metadata(),
            parsed_run=parsed,
            analyzed=analyzed,
        )
        self.assertEqual(report.report_date_iso, "2026-12-02")
        self.assertEqual(report.report_date_display, "December 2, 2026")
        self.assertEqual(len(report.report_hash), 64)


if __name__ == "__main__":
    unittest.main()
