"""X post content generator with X-compliant character counting and thread splitting."""

from __future__ import annotations

import re
from dataclasses import dataclass

from templates.report_template import (
    DISCLAIMER_LINE,
    HASHTAGS,
    format_company_line,
    format_summary_post,
)
from .report_builder import DailyReport

X_MAX_WEIGHTED_CHARS = 280
X_URL_WEIGHTED_LENGTH = 23

_URL_RE = re.compile(r"https?://\S+")


def calculate_x_weighted_length(text: str) -> int:
    """Calculate weighted post length per X's character-counting rules.

    - Every http/https URL counts as 23 characters (t.co wrapping).
    - Non-BMP / wide Unicode characters (ord > 0xFFFF or CJK/emoji ranges) count as 2.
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
        if cp > 0xFFFF or (0x1100 <= cp <= 0x11FF) or (0x2E80 <= cp <= 0x9FFF) or (0x2600 <= cp <= 0x27BF):
            weight += 2
        else:
            weight += 1
    return weight


@dataclass(frozen=True)
class GeneratedThread:
    """Complete single-post or multi-post thread ready for validation/publishing."""

    posts: tuple[str, ...]
    weighted_lengths: tuple[int, ...]

    @property
    def is_thread(self) -> bool:
        return len(self.posts) > 1


def generate_x_posts(
    report: DailyReport, max_chars: int = X_MAX_WEIGHTED_CHARS
) -> GeneratedThread:
    """Generate a single X post or a valid multi-post thread preserving all companies."""
    if report.is_empty:
        raise ValueError("Cannot generate X posts for an empty report.")

    company_lines = [
        format_company_line(idx, comp)
        for idx, comp in enumerate(report.analyzed.companies, start=1)
    ]

    # Try single-post format first
    single_candidate = _build_single_post_candidate(report, company_lines)
    if calculate_x_weighted_length(single_candidate) <= max_chars:
        return GeneratedThread(
            posts=(single_candidate,),
            weighted_lengths=(calculate_x_weighted_length(single_candidate),),
        )

    # Otherwise, build a concise main post + reply thread chunks
    main_post = _build_fit_main_post(report, max_chars=max_chars)
    reply_chunks = _split_company_lines_into_replies(company_lines, max_chars=max_chars)

    all_posts = [main_post, *reply_chunks]
    lengths = tuple(calculate_x_weighted_length(p) for p in all_posts)
    for idx, length in enumerate(lengths):
        if length > max_chars:
            raise ValueError(
                f"Generated post #{idx + 1} exceeds X limit ({length} > {max_chars})."
            )

    return GeneratedThread(posts=tuple(all_posts), weighted_lengths=lengths)


def _build_single_post_candidate(report: DailyReport, company_lines: list[str]) -> str:
    summary = format_summary_post(report, has_thread=False)
    return f"{summary}\n\nCompanies:\n" + "\n".join(company_lines)


def _build_fit_main_post(report: DailyReport, max_chars: int) -> str:
    """Build main post guaranteed to fit within max_chars."""
    full_main = format_summary_post(report, has_thread=True)
    if calculate_x_weighted_length(full_main) <= max_chars:
        return full_main

    # Compact main post while keeping date, aggregate stats, neutral note, and URL
    a = report.analyzed
    compact_lines = [
        f"Daily Carrier Data Changes — {report.brand_name} ({report.report_date_display})",
        f"{a.unique_companies_count} companies | {a.total_field_changes} field changes",
        "",
        "Public carrier record updates only; not an assessment of misconduct.",
        report.brand_website,
        HASHTAGS,
        "1/ Companies below:",
    ]
    compact = "\n".join(compact_lines)
    if calculate_x_weighted_length(compact) <= max_chars:
        return compact

    # Ultra-compact fallback if brand/date is unusually long
    minimal = (
        f"{report.brand_name} Carrier Updates ({report.report_date_display}): "
        f"{a.unique_companies_count} companies, {a.total_field_changes} changes.\n"
        f"{report.brand_website}\n"
        "1/ Details below:"
    )
    return minimal


def _split_company_lines_into_replies(
    company_lines: list[str], max_chars: int
) -> list[str]:
    """Group ordered company lines into reply posts, each <= max_chars."""
    chunks: list[list[str]] = []
    current_chunk: list[str] = []

    # Reserve space for "2/12\n" header prefix
    header_reserve = 10

    for line in company_lines:
        # Truncate an extraordinarily long single company name only if a single line
        # alone exceeds max_chars - header_reserve (never dropping the company).
        if calculate_x_weighted_length(line) > (max_chars - header_reserve):
            line = _fit_single_company_line(line, max_chars - header_reserve)

        candidate_lines = [*current_chunk, line]
        candidate_text = "\n".join(candidate_lines)
        if current_chunk and calculate_x_weighted_length(candidate_text) > (
            max_chars - header_reserve
        ):
            chunks.append(current_chunk)
            current_chunk = [line]
        else:
            current_chunk = candidate_lines

    if current_chunk:
        chunks.append(current_chunk)

    total_posts = len(chunks) + 1
    replies: list[str] = []
    for idx, chunk in enumerate(chunks, start=2):
        header = f"{idx}/{total_posts}"
        replies.append(f"{header}\n" + "\n".join(chunk))
    return replies


def _fit_single_company_line(line: str, limit: int) -> str:
    if calculate_x_weighted_length(line) <= limit:
        return line
    trimmed = line
    while len(trimmed) > 10 and calculate_x_weighted_length(trimmed + "…") > limit:
        trimmed = trimmed[:-1]
    return trimmed + "…"
