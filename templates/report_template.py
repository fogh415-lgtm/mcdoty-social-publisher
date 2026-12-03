"""English templates and neutral phrasing helpers for MCdoty daily threads."""

from __future__ import annotations

from src.change_analyzer import (
    CATEGORY_LABELS,
    CATEGORY_PLURAL_LABELS,
    CompanyChangeSummary,
)
from src.report_builder import DailyReport

DISCLAIMER_LINE = (
    "These updates reflect changes detected in public FMCSA carrier records "
    "and do not, by themselves, indicate wrongdoing."
)
HASHTAGS = "#MCdoty #Trucking #Freight #CarrierData"


def format_category_list(categories: tuple[str, ...]) -> str:
    """Format canonical category keys into concise English labels."""
    labels = [CATEGORY_LABELS.get(cat, "Other info") for cat in categories]
    if not labels:
        return "Company info"
    if len(labels) == 1:
        return labels[0]
    if len(labels) == 2:
        return f"{labels[0]} & {labels[1].lower()}"
    head = ", ".join(labels[:-1])
    return f"{head} & {labels[-1].lower()}"


def format_company_line(company: CompanyChangeSummary) -> str:
    """Format one compact company entry without exposing any sensitive values."""
    cat_phrase = format_category_list(company.categories)
    state_part = f" ({company.state})" if company.state else ""
    return f"• DOT {company.dot_number}{state_part} {company.company_name} — {cat_phrase}"


def format_opening_post(report: DailyReport) -> str:
    """Render Post 1: date, daily summary, and aggregate counts."""
    a = report.analyzed
    lines = [
        f"Daily Carrier Data Changes — {report.brand_name}",
        f"Date: {report.report_date_display} ({report.report_timezone})",
        "",
        f"• {a.unique_companies_count} affected companies",
        f"• {a.total_field_changes} verified field changes",
    ]
    for cat, count in a.changes_per_category.items():
        label = CATEGORY_PLURAL_LABELS.get(cat, "other changes")
        lines.append(f"• {count} {label}")
    return "\n".join(lines)


def format_conclusion_post(report: DailyReport, post_num: int, total_posts: int) -> str:
    """Render the final conclusion post."""
    return (
        f"{post_num}/{total_posts}\n"
        f"{DISCLAIMER_LINE}\n\n"
        f"Explore carrier records: {report.brand_website}\n"
        f"{HASHTAGS}"
    )
