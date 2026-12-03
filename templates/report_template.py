"""English templates and neutral phrasing helpers for MCdoty daily posts."""

from __future__ import annotations

from src.change_analyzer import (
    CATEGORY_LABELS,
    CATEGORY_PLURAL_LABELS,
    CompanyChangeSummary,
)
from src.report_builder import DailyReport

DISCLAIMER_LINE = (
    "These updates reflect changes detected in available public carrier records. "
    "They do not, by themselves, indicate wrongdoing."
)
HASHTAGS = "#MCdoty #Trucking #Freight #CarrierData"


def format_category_list(categories: tuple[str, ...]) -> str:
    """Format canonical category keys into natural English prose."""
    labels = [CATEGORY_LABELS.get(cat, "Other company information") for cat in categories]
    if not labels:
        return "Company information"
    if len(labels) == 1:
        return labels[0]
    if len(labels) == 2:
        return f"{labels[0]} and {labels[1].lower()}"
    head = ", ".join(labels[:-1])
    return f"{head}, and {labels[-1].lower()}"


def format_company_line(index: int, company: CompanyChangeSummary) -> str:
    """Format one company entry without exposing any sensitive old/new values."""
    cat_phrase = format_category_list(company.categories)
    state_part = f", {company.state}" if company.state else ""
    return (
        f"{index}. {company.company_name} (DOT {company.dot_number}{state_part}) "
        f"— {cat_phrase} changed."
    )


def format_summary_post(report: DailyReport, has_thread: bool) -> str:
    """Render the main summary post."""
    a = report.analyzed
    lines = [
        f"Daily Carrier Data Changes — {report.brand_name}",
        f"Date: {report.report_date_display}",
        "",
        f"• {a.unique_companies_count} companies with detected changes",
        f"• {a.total_field_changes} total field changes",
    ]
    for cat, count in a.changes_per_category.items():
        label = CATEGORY_PLURAL_LABELS.get(cat, "other changes")
        lines.append(f"• {count} {label}")

    lines.extend(["", DISCLAIMER_LINE, "", report.brand_website, HASHTAGS])
    if has_thread:
        lines.append("1/ Thread with affected companies below.")
    return "\n".join(lines)
