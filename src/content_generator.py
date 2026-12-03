"""X post content generator: exactly one concise connected thread per day."""

from __future__ import annotations

import re
from dataclasses import dataclass

from templates.report_template import (
    format_company_line,
    format_conclusion_post,
    format_opening_post,
)
from .report_builder import DailyReport

X_MAX_WEIGHTED_CHARS = 280
X_URL_WEIGHTED_LENGTH = 23

_URL_RE = re.compile(r"https?://\S+")


def calculate_x_weighted_length(text: str) -> int:
    """Calculate weighted post length per X's character-counting rules.

    - Every http/https URL counts as 23 characters (t.co wrapping).
    - Non-BMP / wide Unicode characters count as 2.
    - Standard BMP characters count as 1.
    """
    if not text:
        return 0

    total = 0
    pos = 0
    for match in _URL_RE.finditer(text):
        before = text[pos : match.start()]
        total += _weighted_char_sum(before)
        total += X_URL_WEIGHTED_LENGTH
        pos = match.end()
    total += _weighted_char_sum(text[pos:])
    return total


def _weighted_char_sum(segment: str) -> int:
    weight = 0
    for ch in segment:
        cp = ord(ch)
        if (
            cp > 0xFFFF
            or (0x1100 <= cp <= 0x11FF)
            or (0x2E80 <= cp <= 0x9FFF)
            or (0x2600 <= cp <= 0x27BF)
        ):
            weight += 2
        else:
            weight += 1
    return weight


@dataclass(frozen=True)
class GeneratedThread:
    """Single daily X thread (opening summary -> detail posts -> conclusion)."""

    posts: tuple[str, ...]
    weighted_lengths: tuple[int, ...]

    @property
    def is_thread(self) -> bool:
        return len(self.posts) > 1


def generate_x_posts(
    report: DailyReport, max_chars: int = X_MAX_WEIGHTED_CHARS
) -> GeneratedThread:
    """Generate exactly ONE concise X thread for today's validated report.

    Structure:
      1. Opening post: date, daily summary, total affected companies & changes.
      2..N-1. Grouped detail posts: today's affected companies & changed categories.
      N. Conclusion post: neutral public-record note, website, and hashtags.
    """
    if report.is_empty:
        raise ValueError("Cannot generate an X thread for an empty (no_changes) report.")

    company_lines = [format_company_line(comp) for comp in report.analyzed.companies]
    detail_chunks = _pack_detail_chunks(company_lines, max_chars=max_chars)

    total_posts = 1 + len(detail_chunks) + 1  # opening + details + conclusion
    opening = _build_fit_opening_post(report, total_posts=total_posts, max_chars=max_chars)
    detail_posts = [
        f"{idx}/{total_posts}\n" + "\n".join(chunk)
        for idx, chunk in enumerate(detail_chunks, start=2)
    ]
    conclusion = format_conclusion_post(report, post_num=total_posts, total_posts=total_posts)

    all_posts = [opening, *detail_posts, conclusion]
    lengths = tuple(calculate_x_weighted_length(p) for p in all_posts)
    for idx, length in enumerate(lengths, start=1):
        if length > max_chars:
            raise ValueError(
                f"Generated thread post {idx}/{total_posts} exceeds X limit ({length} > {max_chars})."
            )

    return GeneratedThread(posts=tuple(all_posts), weighted_lengths=lengths)


def _build_fit_opening_post(
    report: DailyReport, total_posts: int, max_chars: int
) -> str:
    base = format_opening_post(report)
    candidate = f"1/{total_posts} {base}"
    if calculate_x_weighted_length(candidate) <= max_chars:
        return candidate

    a = report.analyzed
    compact = (
        f"1/{total_posts} Daily Carrier Data Changes — {report.brand_name}\n"
        f"Date: {report.report_date_display}\n"
        f"• {a.unique_companies_count} affected companies\n"
        f"• {a.total_field_changes} verified field changes"
    )
    return compact


def _pack_detail_chunks(
    company_lines: list[str], max_chars: int
) -> list[list[str]]:
    """Pack company detail lines into concise chunks within max_chars."""
    chunks: list[list[str]] = []
    current_chunk: list[str] = []
    header_reserve = 10  # room for "12/25\n"

    for line in company_lines:
        if calculate_x_weighted_length(line) > (max_chars - header_reserve):
            line = _fit_single_company_line(line, max_chars - header_reserve)

        candidate = [*current_chunk, line]
        if current_chunk and calculate_x_weighted_length("\n".join(candidate)) > (
            max_chars - header_reserve
        ):
            chunks.append(current_chunk)
            current_chunk = [line]
        else:
            current_chunk = candidate

    if current_chunk:
        chunks.append(current_chunk)

    return chunks


def _fit_single_company_line(line: str, limit: int) -> str:
    if calculate_x_weighted_length(line) <= limit:
        return line
    trimmed = line
    while len(trimmed) > 10 and calculate_x_weighted_length(trimmed + "…") > limit:
        trimmed = trimmed[:-1]
    return trimmed + "…"
