"""Persistent duplicate-publication protection and partial-thread state tracking."""

from __future__ import annotations

import base64
import json
import logging
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests

logger = logging.getLogger(__name__)


@dataclass
class PublicationRecord:
    """State record for a single daily report publication attempt."""

    report_date: str
    source_run_id: int
    source_commit_sha: str
    report_hash: str
    status: str  # "published" | "partial" | "no_changes" | "waiting_for_source" | "pending_review" | "failed"
    main_post_id: str = ""
    reply_post_ids: list[str] = field(default_factory=list)
    published_at: str = ""
    token_refreshed_at: str = ""


class PublicationStateStore:
    """Manages persistent publication state (GitHub branch or local file)."""

    def __init__(self, records: list[PublicationRecord] | None = None) -> None:
        self.records: list[PublicationRecord] = records or []

    def find_existing_for_date(self, report_date: str) -> PublicationRecord | None:
        """Return any completed/partial/no_changes record for report_date."""
        for rec in self.records:
            if rec.status in {"published", "partial", "no_changes"} and rec.report_date == report_date:
                return rec
        return None

    def find_existing(
        self, report_hash: str, source_run_id: int, report_date: str
    ) -> PublicationRecord | None:
        """Return matching published or partial record to prevent duplicate posts."""
        for rec in self.records:
            if rec.status in {"published", "partial", "no_changes"} and (
                rec.report_date == report_date
                or rec.report_hash == report_hash
                or rec.source_run_id == source_run_id
            ):
                return rec
        return None

    def upsert(self, record: PublicationRecord) -> None:
        """Insert or update a record keyed by report_hash (or report_date for pending/waiting)."""
        for idx, existing in enumerate(self.records):
            if record.report_hash and existing.report_hash == record.report_hash:
                self.records[idx] = record
                return
            if existing.report_date == record.report_date and not existing.report_hash:
                self.records[idx] = record
                return
        self.records.append(record)

    def to_json(self) -> str:
        return json.dumps(
            {"records": [asdict(r) for r in self.records]},
            indent=2,
            sort_keys=True,
        )

    @classmethod
    def from_json(cls, raw: str) -> "PublicationStateStore":
        if not raw.strip():
            return cls([])
        data = json.loads(raw)
        records = [PublicationRecord(**item) for item in data.get("records", [])]
        return cls(records)


class LocalStateBackend:
    """Local JSON file backend for tests and local runs."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def load(self) -> PublicationStateStore:
        if not self.path.is_file():
            return PublicationStateStore([])
        return PublicationStateStore.from_json(self.path.read_text(encoding="utf-8"))

    def save(self, store: PublicationStateStore) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(store.to_json(), encoding="utf-8")


class GitHubBranchStateBackend:
    """Persists publication_state.json on a dedicated branch in mcdoty-social-publisher."""

    BASE_URL = "https://api.github.com"

    def __init__(
        self,
        repository: str,
        branch: str,
        file_path: str,
        token: str,
        session: requests.Session | None = None,
        timeout: int = 20,
    ) -> None:
        self.repository = repository
        self.branch = branch
        self.file_path = file_path
        self.token = token
        self.session = session or requests.Session()
        self.timeout = timeout
        self._last_sha: str | None = None

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "mcdoty-social-publisher/1.0",
        }

    def _ensure_branch(self) -> None:
        ref_url = f"{self.BASE_URL}/repos/{self.repository}/git/ref/heads/{self.branch}"
        resp = self.session.get(ref_url, headers=self._headers(), timeout=self.timeout)
        if resp.status_code == 200:
            return
        # Create branch from default branch
        repo_resp = self.session.get(
            f"{self.BASE_URL}/repos/{self.repository}",
            headers=self._headers(),
            timeout=self.timeout,
        )
        repo_resp.raise_for_status()
        default_branch = repo_resp.json()["default_branch"]
        base_ref = self.session.get(
            f"{self.BASE_URL}/repos/{self.repository}/git/ref/heads/{default_branch}",
            headers=self._headers(),
            timeout=self.timeout,
        )
        base_ref.raise_for_status()
        base_sha = base_ref.json()["object"]["sha"]
        create_resp = self.session.post(
            f"{self.BASE_URL}/repos/{self.repository}/git/refs",
            headers=self._headers(),
            json={"ref": f"refs/heads/{self.branch}", "sha": base_sha},
            timeout=self.timeout,
        )
        if create_resp.status_code not in (200, 201, 422):
            create_resp.raise_for_status()

    def load(self) -> PublicationStateStore:
        url = f"{self.BASE_URL}/repos/{self.repository}/contents/{self.file_path}"
        resp = self.session.get(
            url,
            headers=self._headers(),
            params={"ref": self.branch},
            timeout=self.timeout,
        )
        if resp.status_code == 404:
            self._last_sha = None
            return PublicationStateStore([])
        resp.raise_for_status()
        data: dict[str, Any] = resp.json()
        self._last_sha = data.get("sha")
        raw = base64.b64decode(data["content"]).decode("utf-8")
        return PublicationStateStore.from_json(raw)

    def save(self, store: PublicationStateStore) -> None:
        self._ensure_branch()
        url = f"{self.BASE_URL}/repos/{self.repository}/contents/{self.file_path}"
        encoded = base64.b64encode(store.to_json().encode("utf-8")).decode("ascii")
        payload: dict[str, Any] = {
            "message": f"chore(state): update publication state {datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')}",
            "content": encoded,
            "branch": self.branch,
        }
        if self._last_sha:
            payload["sha"] = self._last_sha
        resp = self.session.put(
            url, headers=self._headers(), json=payload, timeout=self.timeout
        )
        resp.raise_for_status()
        self._last_sha = resp.json().get("content", {}).get("sha")
