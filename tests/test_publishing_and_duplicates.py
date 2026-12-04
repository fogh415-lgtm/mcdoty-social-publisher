"""Tests for DRY_RUN safety, duplicate protection, OAuth refresh/rotation, and X API failures."""

import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock

from src.change_analyzer import analyze_scan_changes
from src.config import PublisherConfig
from src.content_generator import generate_x_posts
from src.data_validator import ParsedScanRun, RawCompanyChange
from src.oauth_manager import OAuthError, OAuthTokenBundle, XOAuth2Manager
from src.publication_manager import publish_report, record_no_changes
from src.report_builder import build_daily_report
from src.source_reader import SourceRunMetadata
from src.state_manager import LocalStateBackend, PublicationRecord
from src.x_client import XClient, XMediaUploadError, XPostCreationError


class TestPublishingAndDuplicates(unittest.TestCase):
    def _make_config(self, publish_mode: str = "draft", x_enabled: bool = False) -> PublisherConfig:
        return PublisherConfig(
            x_client_id="cid",
            x_client_secret="csec",
            x_access_token="acc_tok",
            x_refresh_token="ref_tok",
            x_enabled=x_enabled,
            publish_mode=publish_mode,
            source_repository="fogh415-lgtm/app-scraper",
            source_workflow_name="Dotio Daily FMCSA Scan",
            source_log_path="logs/scan_history.md",
            source_github_token="",
            publisher_repository="fogh415-lgtm/mcdoty-social-publisher",
            publisher_github_token="",
            report_timezone="America/New_York",
            report_language="en",
            brand_name="MCdoty",
            brand_website="https://mcdoty.com",
            generate_report_image=False,
            duplicate_protection=True,
            state_branch="publisher-state",
            state_file_path="state/publication_state.json",
            output_dir=Path("output"),
        )

    def _make_report(self, count: int = 2):
        companies = tuple(
            RawCompanyChange(str(400000 + i), f"SYNTHETIC CO {i}", "CA", ("PHONE",))
            for i in range(1, count + 1)
        )
        parsed = ParsedScanRun(
            run_timestamp_utc=datetime(2026, 12, 3, 15, 0, tzinfo=timezone.utc),
            scan_date_range="2026-11-29 to 2026-12-03",
            carriers_fetched=100,
            new_carriers=50,
            clean_updates=48,
            skipped=0,
            errors=0,
            reported_identity_changes=count,
            companies=companies,
        )
        analyzed = analyze_scan_changes(parsed)
        meta = SourceRunMetadata(
            repository="fogh415-lgtm/app-scraper",
            run_id=777,
            workflow_name="Dotio Daily FMCSA Scan",
            run_created_at="2026-12-03T15:00:00Z",
            run_updated_at="2026-12-03T15:02:00Z",
            run_url="https://example.invalid/run/777",
            commit_sha="sha777",
            commit_date="2026-12-03T15:02:00Z",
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

    def test_dry_run_never_calls_x(self):
        cfg = self._make_config(publish_mode="draft", x_enabled=False)
        report = self._make_report()
        thread = generate_x_posts(report)
        x_client = MagicMock()
        with tempfile.TemporaryDirectory() as tmp:
            backend = LocalStateBackend(Path(tmp) / "state.json")
            res = publish_report(cfg, report, thread, None, backend, x_client=x_client)
            self.assertIsNone(res)
            x_client.create_post.assert_not_called()

    def test_duplicate_protection_skips_published_report(self):
        cfg = self._make_config(publish_mode="live", x_enabled=True)
        report = self._make_report()
        thread = generate_x_posts(report)
        x_client = MagicMock()
        oauth = MagicMock()

        with tempfile.TemporaryDirectory() as tmp:
            backend = LocalStateBackend(Path(tmp) / "state.json")
            store = backend.load()
            store.upsert(
                PublicationRecord(
                    report_date=report.report_date_iso,
                    source_run_id=report.source_metadata.run_id,
                    source_commit_sha=report.source_metadata.commit_sha,
                    report_hash=report.report_hash,
                    status="published",
                    main_post_id="999001",
                )
            )
            backend.save(store)

            res = publish_report(
                cfg, report, thread, None, backend, oauth_manager=oauth, x_client=x_client
            )
            self.assertEqual(res.main_post_id, "999001")
            x_client.create_post.assert_not_called()

    def test_oauth_refresh_and_rotation(self):
        session = MagicMock()
        resp = MagicMock()
        resp.status_code = 200
        resp.json.return_value = {
            "access_token": "new_access_123",
            "refresh_token": "new_refresh_456",
            "token_type": "bearer",
            "expires_in": 7200,
            "scope": "tweet.read tweet.write users.read media.write offline.access",
        }
        session.post.return_value = resp
        mgr = XOAuth2Manager("cid", "csec", session=session)
        bundle = mgr.refresh_access_token("old_refresh_000")
        self.assertTrue(bundle.rotated)
        self.assertEqual(bundle.access_token, "new_access_123")
        self.assertEqual(bundle.refresh_token, "new_refresh_456")

    def test_partial_thread_failure_records_partial_state(self):
        cfg = self._make_config(publish_mode="live", x_enabled=True)
        report = self._make_report(count=10)
        thread = generate_x_posts(report)
        self.assertTrue(thread.is_thread)

        oauth = MagicMock()
        oauth.validate_user_context.return_value = {"id": "1", "username": "mcdoty"}
        x_client = MagicMock()
        x_client.upload_image.return_value = "media_partial_1"
        x_client.create_post.side_effect = ["post_main_1", XPostCreationError("HTTP 500")]

        with tempfile.TemporaryDirectory() as tmp:
            backend = LocalStateBackend(Path(tmp) / "state.json")
            with self.assertRaises(XPostCreationError):
                publish_report(
                    cfg, report, thread, None, backend, oauth_manager=oauth, x_client=x_client
                )
            saved = backend.load().records[0]
            self.assertEqual(saved.status, "partial")
            self.assertEqual(saved.main_post_id, "post_main_1")

    def test_media_upload_failure_raises_cleanly(self):
        session = MagicMock()
        resp = MagicMock()
        resp.status_code = 403
        session.post.return_value = resp
        client = XClient("tok", session=session, max_retries=0)
        with tempfile.TemporaryDirectory() as tmp:
            img = Path(tmp) / "test.png"
            img.write_bytes(b"png")
            with self.assertRaises(XMediaUploadError):
                client.upload_image(img)

    def test_media_upload_succeeds_and_returns_media_id(self):
        session = MagicMock()
        resp = MagicMock()
        resp.status_code = 200
        resp.json.return_value = {"data": {"id": "1889900112233"}}
        session.post.return_value = resp
        client = XClient("tok", session=session, max_retries=0)
        media_id = client.upload_image(Path("assets/dotio-breaking-news.png"))
        self.assertEqual(media_id, "1889900112233")
        session.post.assert_called_once()

    def test_rerun_same_date_with_new_run_id_skips_duplicate_thread(self):
        cfg = self._make_config(publish_mode="live", x_enabled=True)
        report = self._make_report(count=3)
        thread = generate_x_posts(report)
        x_client = MagicMock()
        oauth = MagicMock()

        with tempfile.TemporaryDirectory() as tmp:
            backend = LocalStateBackend(Path(tmp) / "state.json")
            store = backend.load()
            # Previously published on same date with a DIFFERENT run_id and hash
            store.upsert(
                PublicationRecord(
                    report_date=report.report_date_iso,
                    source_run_id=11111,
                    source_commit_sha="other_sha",
                    report_hash="different_hash",
                    status="published",
                    main_post_id="888001",
                )
            )
            backend.save(store)

            res = publish_report(
                cfg, report, thread, None, backend, oauth_manager=oauth, x_client=x_client
            )
            self.assertEqual(res.main_post_id, "888001")
            x_client.create_post.assert_not_called()

    def test_partial_failure_prevents_second_thread_on_rerun(self):
        cfg = self._make_config(publish_mode="live", x_enabled=True)
        report = self._make_report(count=4)
        thread = generate_x_posts(report)
        x_client = MagicMock()
        oauth = MagicMock()

        with tempfile.TemporaryDirectory() as tmp:
            backend = LocalStateBackend(Path(tmp) / "state.json")
            store = backend.load()
            store.upsert(
                PublicationRecord(
                    report_date=report.report_date_iso,
                    source_run_id=report.source_metadata.run_id,
                    source_commit_sha=report.source_metadata.commit_sha,
                    report_hash=report.report_hash,
                    status="partial",
                    main_post_id="partial_main_1",
                )
            )
            backend.save(store)

            res = publish_report(
                cfg, report, thread, None, backend, oauth_manager=oauth, x_client=x_client
            )
            self.assertEqual(res.status, "partial")
            x_client.create_post.assert_not_called()

    def test_record_no_changes_persists_status(self):
        report = self._make_report(count=0)
        with tempfile.TemporaryDirectory() as tmp:
            backend = LocalStateBackend(Path(tmp) / "state.json")
            rec = record_no_changes(report, backend)
            self.assertEqual(rec.status, "no_changes")
            self.assertEqual(rec.main_post_id, "")
            saved = backend.load().records[0]
            self.assertEqual(saved.status, "no_changes")

    def test_fixed_image_attached_to_main_post_only_not_replies(self):
        cfg = self._make_config(publish_mode="live", x_enabled=True)
        report = self._make_report(count=10)
        thread = generate_x_posts(report)
        self.assertGreaterEqual(len(thread.posts), 3)

        oauth = MagicMock()
        oauth.validate_user_context.return_value = {"id": "1", "username": "mcdoty"}
        x_client = MagicMock()
        x_client.upload_image.return_value = "media_98765"
        x_client.create_post.side_effect = [f"post_{i}" for i in range(len(thread.posts))]

        with tempfile.TemporaryDirectory() as tmp:
            backend = LocalStateBackend(Path(tmp) / "state.json")
            rec = publish_report(
                cfg,
                report,
                thread,
                Path("assets/dotio-breaking-news.png"),
                backend,
                oauth_manager=oauth,
                x_client=x_client,
            )
            self.assertEqual(rec.status, "published")
            self.assertEqual(rec.main_post_id, "post_0")
            # Uploaded exactly once
            x_client.upload_image.assert_called_once_with(Path("assets/dotio-breaking-news.png"))
            # Main post includes media_ids; replies do not
            calls = x_client.create_post.call_args_list
            self.assertEqual(calls[0].kwargs.get("media_ids"), ["media_98765"])
            for reply_call in calls[1:]:
                self.assertIsNone(reply_call.kwargs.get("media_ids"))

    def test_missing_fixed_image_prevents_publication(self):
        cfg = self._make_config(publish_mode="live", x_enabled=True)
        report = self._make_report(count=2)
        thread = generate_x_posts(report)
        oauth = MagicMock()
        x_client = MagicMock()

        with tempfile.TemporaryDirectory() as tmp:
            backend = LocalStateBackend(Path(tmp) / "state.json")
            missing_path = Path(tmp) / "does-not-exist.png"
            with self.assertRaises(XMediaUploadError):
                publish_report(
                    cfg,
                    report,
                    thread,
                    missing_path,
                    backend,
                    oauth_manager=oauth,
                    x_client=x_client,
                )
            x_client.create_post.assert_not_called()
            self.assertEqual(len(backend.load().records), 0)

    def test_upload_failure_prevents_publication(self):
        cfg = self._make_config(publish_mode="live", x_enabled=True)
        report = self._make_report(count=2)
        thread = generate_x_posts(report)
        oauth = MagicMock()
        oauth.validate_user_context.return_value = {"id": "1", "username": "mcdoty"}
        x_client = MagicMock()
        x_client.upload_image.side_effect = XMediaUploadError("X media upload failed (HTTP 403)")

        with tempfile.TemporaryDirectory() as tmp:
            backend = LocalStateBackend(Path(tmp) / "state.json")
            with self.assertRaises(XMediaUploadError):
                publish_report(
                    cfg,
                    report,
                    thread,
                    Path("assets/dotio-breaking-news.png"),
                    backend,
                    oauth_manager=oauth,
                    x_client=x_client,
                )
            x_client.create_post.assert_not_called()
            self.assertEqual(len(backend.load().records), 0)


if __name__ == "__main__":
    unittest.main()
