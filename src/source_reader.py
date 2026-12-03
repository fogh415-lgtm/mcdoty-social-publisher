"""Read-only GitHub API client for discovering and fetching app-scraper outputs."""

from __future__ import annotations

import base64
import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import requests

logger = logging.getLogger(__name__)


class SourceError(Exception):
    """Base exception for source-output discovery and retrieval."""


class SourceRunFailedError(SourceError):
    """Raised when the latest scheduled scraper run failed or has not succeeded."""


class SourceRunNotFoundError(SourceError):
    """Raised when no matching scheduled scraper run is found."""


class SourceOutputUnavailableError(SourceError):
    """Raised when the expected log output file cannot be located."""


class SourceDownloadError(SourceError):
    """Raised when downloading the source output fails."""


@dataclass(frozen=True)
class SourceRunMetadata:
    """Verified metadata for the source scraper run and log commit."""

    repository: str
    run_id: int
    workflow_name: str
    run_created_at: str
    run_updated_at: str
    run_url: str
    commit_sha: str
    commit_date: str
    log_path: str


class GitHubSourceReader:
    """Strictly READ-ONLY client for reading app-scraper outputs via GitHub REST API."""

    BASE_URL = "https://api.github.com"

    def __init__(
        self,
        repository: str,
        workflow_name: str = "Dotio Daily FMCSA Scan",
        log_path: str = "logs/scan_history.md",
        token: str = "",
        session: requests.Session | None = None,
        timeout: int = 30,
    ) -> None:
        self.repository = repository
        self.workflow_name = workflow_name
        self.log_path = log_path
        self.token = token
        self.timeout = timeout
        self.session = session or requests.Session()

    def _headers(self) -> dict[str, str]:
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "mcdoty-social-publisher/1.0",
        }
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        return headers

    def _get_json(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any] | list[Any]:
        url = f"{self.BASE_URL}{path}"
        try:
            resp = self.session.get(
                url, headers=self._headers(), params=params, timeout=self.timeout
            )
        except requests.RequestException as exc:
            raise SourceDownloadError(f"Network error querying GitHub API: {exc}") from exc

        if resp.status_code == 404:
            raise SourceOutputUnavailableError(
                f"GitHub resource not found (or insufficient read permissions): {path}"
            )
        if resp.status_code in (401, 403):
            raise SourceDownloadError(
                f"GitHub API access denied ({resp.status_code}) for {path}."
            )
        if resp.status_code >= 400:
            raise SourceDownloadError(
                f"GitHub API error {resp.status_code} for {path}."
            )
        return resp.json()

    def get_latest_successful_scheduled_run(self) -> dict[str, Any]:
        """Find the latest completed scheduled run for the target scraper workflow."""
        data = self._get_json(
            f"/repos/{self.repository}/actions/runs",
            params={"event": "schedule", "status": "completed", "per_page": 20},
        )
        runs = data.get("workflow_runs", []) if isinstance(data, dict) else []
        matching = [r for r in runs if r.get("name") == self.workflow_name]
        if not matching:
            raise SourceRunNotFoundError(
                f"No completed scheduled runs found for workflow {self.workflow_name!r} in {self.repository}."
            )

        latest = matching[0]
        if latest.get("conclusion") != "success":
            # Check if there is a prior successful run, or report failure clearly
            raise SourceRunFailedError(
                f"Latest scheduled run {latest.get('id')} concluded with "
                f"{latest.get('conclusion')!r} (expected 'success')."
            )
        return latest

    def get_matching_log_commit(self, run: dict[str, Any]) -> dict[str, Any]:
        """Find the commit on log_path corresponding to the verified scraper run."""
        commits = self._get_json(
            f"/repos/{self.repository}/commits",
            params={"path": self.log_path, "per_page": 10},
        )
        if not isinstance(commits, list) or not commits:
            raise SourceOutputUnavailableError(
                f"No commits found for {self.log_path} in {self.repository}."
            )

        run_updated = _parse_iso_dt(run["updated_at"])
        run_created = _parse_iso_dt(run["created_at"])

        # Prefer a commit authored/committed within the run window (with 5-min buffer)
        for commit in commits:
            commit_date_str = commit.get("commit", {}).get("committer", {}).get("date", "")
            if not commit_date_str:
                continue
            commit_dt = _parse_iso_dt(commit_date_str)
            if (run_created.timestamp() - 60) <= commit_dt.timestamp() <= (run_updated.timestamp() + 300):
                return commit

        # Fallback: latest commit at or before run_updated + 5 min
        for commit in commits:
            commit_date_str = commit.get("commit", {}).get("committer", {}).get("date", "")
            if not commit_date_str:
                continue
            commit_dt = _parse_iso_dt(commit_date_str)
            if commit_dt <= run_updated:
                return commit

        return commits[0]

    def fetch_log_content(self, ref_sha: str) -> str:
        """Fetch logs/scan_history.md at ref_sha using Git Trees + Blobs API."""
        tree = self._get_json(
            f"/repos/{self.repository}/git/trees/{ref_sha}",
            params={"recursive": "1"},
        )
        entries = tree.get("tree", []) if isinstance(tree, dict) else []
        blob_sha = None
        for item in entries:
            if item.get("type") == "blob" and item.get("path") == self.log_path:
                blob_sha = item.get("sha")
                break

        if not blob_sha:
            raise SourceOutputUnavailableError(
                f"{self.log_path} not found in tree {ref_sha}."
            )

        blob = self._get_json(f"/repos/{self.repository}/git/blobs/{blob_sha}")
        if not isinstance(blob, dict) or "content" not in blob:
            raise SourceDownloadError(f"Blob {blob_sha} did not return content.")

        encoding = blob.get("encoding", "base64")
        if encoding != "base64":
            raise SourceDownloadError(f"Unsupported blob encoding: {encoding!r}")

        raw_bytes = base64.b64decode(blob["content"])
        return raw_bytes.decode("utf-8", errors="replace")

    def fetch_latest_scan_output(self) -> tuple[SourceRunMetadata, str]:
        """Verify latest successful scheduled run and return its metadata + latest scan block."""
        run = self.get_latest_successful_scheduled_run()
        commit = self.get_matching_log_commit(run)
        commit_sha = commit["sha"]
        commit_date = commit.get("commit", {}).get("committer", {}).get("date", "")

        full_markdown = self.fetch_log_content(commit_sha)
        latest_block = extract_latest_scan_block(full_markdown)

        metadata = SourceRunMetadata(
            repository=self.repository,
            run_id=int(run["id"]),
            workflow_name=str(run.get("name", self.workflow_name)),
            run_created_at=str(run.get("created_at", "")),
            run_updated_at=str(run.get("updated_at", "")),
            run_url=str(run.get("html_url", "")),
            commit_sha=commit_sha,
            commit_date=commit_date,
            log_path=self.log_path,
        )
        logger.info(
            "Verified source run_id=%s commit=%s updated_at=%s",
            metadata.run_id,
            metadata.commit_sha[:10],
            metadata.run_updated_at,
        )
        return metadata, latest_block


def extract_latest_scan_block(markdown_text: str) -> str:
    """Extract the newest (topmost) `## Scan Run:` section from logs/scan_history.md."""
    marker = "## Scan Run:"
    start_idx = markdown_text.find(marker)
    if start_idx == -1:
        raise SourceOutputUnavailableError(
            "No '## Scan Run:' header found in scan_history.md."
        )

    next_idx = markdown_text.find(f"\n{marker}", start_idx + len(marker))
    if next_idx == -1:
        return markdown_text[start_idx:].strip()
    return markdown_text[start_idx:next_idx].strip()


def _parse_iso_dt(value: str) -> datetime:
    cleaned = value.strip()
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    dt = datetime.fromisoformat(cleaned)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt
