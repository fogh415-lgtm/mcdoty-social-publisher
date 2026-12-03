"""Change normalization, company grouping (by USDOT), and statistics analysis."""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass

from .data_validator import ParsedScanRun

# Canonical field-category definitions supported by app-scraper outputs
FIELD_CATEGORY_MAP: dict[str, tuple[str, str]] = {
    "LEGAL_NAME": ("legal_name", "Legal company name"),
    "DBA_NAME": ("dba_name", "DBA name"),
    "PHONE": ("phone_number", "Phone number"),
    "CELL_PHONE": ("phone_number", "Phone number"),
    "EMAIL_ADDRESS": ("email_address", "Email address"),
    "PHY_STREET": ("physical_address", "Physical address"),
    "PHY_CITY": ("physical_address", "Physical address"),
    "PHY_STATE": ("physical_address", "Physical address"),
    "PHY_ZIP": ("physical_address", "Physical address"),
    "MAIL_STREET": ("mailing_address", "Mailing address"),
    "MAIL_CITY": ("mailing_address", "Mailing address"),
    "MAIL_STATE": ("mailing_address", "Mailing address"),
    "MAIL_ZIP": ("mailing_address", "Mailing address"),
    "STATUS_CODE": ("company_status", "Company status"),
    "CARRIER_OPERATION": ("operating_authority", "Operating authority"),
}

CATEGORY_DISPLAY_ORDER: tuple[str, ...] = (
    "phone_number",
    "email_address",
    "legal_name",
    "dba_name",
    "physical_address",
    "mailing_address",
    "company_status",
    "operating_authority",
    "other",
)

CATEGORY_LABELS: dict[str, str] = {
    "phone_number": "Phone number",
    "email_address": "Email address",
    "legal_name": "Legal company name",
    "dba_name": "DBA name",
    "physical_address": "Physical address",
    "mailing_address": "Mailing address",
    "company_status": "Company status",
    "operating_authority": "Operating authority",
    "other": "Other company information",
}

CATEGORY_PLURAL_LABELS: dict[str, str] = {
    "phone_number": "phone number changes",
    "email_address": "email address changes",
    "legal_name": "legal company name changes",
    "dba_name": "DBA name changes",
    "physical_address": "physical address changes",
    "mailing_address": "mailing address changes",
    "company_status": "company status changes",
    "operating_authority": "operating authority changes",
    "other": "other company information changes",
}


@dataclass(frozen=True)
class CompanyChangeSummary:
    """Single deduplicated company entry with normalized change categories."""

    dot_number: str
    company_name: str
    state: str
    categories: tuple[str, ...]  # canonical category keys in deterministic order
    raw_field_change_count: int


@dataclass(frozen=True)
class AnalyzedChanges:
    """Aggregated, privacy-safe change analysis for a single scan run."""

    companies: tuple[CompanyChangeSummary, ...]
    unique_companies_count: int
    total_field_changes: int
    changes_per_category: dict[str, int]
    companies_per_category: dict[str, int]

    @property
    def is_empty(self) -> bool:
        return self.unique_companies_count == 0


def normalize_field_to_category(raw_field: str) -> str:
    """Normalize a raw FMCSA field name into a canonical change category key."""
    key = raw_field.strip().upper()
    if key in FIELD_CATEGORY_MAP:
        return FIELD_CATEGORY_MAP[key][0]
    return "other"


def analyze_scan_changes(parsed_run: ParsedScanRun) -> AnalyzedChanges:
    """Group verified field changes by USDOT number and compute non-double-counted metrics."""
    grouped: OrderedDict[str, dict] = OrderedDict()

    changes_per_category: dict[str, int] = {}
    companies_per_category_sets: dict[str, set[str]] = {}
    total_field_changes = 0

    for rec in parsed_run.companies:
        dot = rec.dot_number
        if dot not in grouped:
            grouped[dot] = {
                "dot_number": dot,
                "company_name": rec.company_name,
                "state": rec.state,
                "categories": [],
                "raw_count": 0,
            }

        entry = grouped[dot]
        for raw_field in rec.changed_fields:
            cat = normalize_field_to_category(raw_field)
            total_field_changes += 1
            entry["raw_count"] += 1
            changes_per_category[cat] = changes_per_category.get(cat, 0) + 1
            companies_per_category_sets.setdefault(cat, set()).add(dot)
            if cat not in entry["categories"]:
                entry["categories"].append(cat)

    summaries: list[CompanyChangeSummary] = []
    order_index = {cat: idx for idx, cat in enumerate(CATEGORY_DISPLAY_ORDER)}

    for item in grouped.values():
        sorted_cats = tuple(
            sorted(item["categories"], key=lambda c: order_index.get(c, 999))
        )
        summaries.append(
            CompanyChangeSummary(
                dot_number=item["dot_number"],
                company_name=item["company_name"],
                state=item["state"],
                categories=sorted_cats,
                raw_field_change_count=item["raw_count"],
            )
        )

    ordered_changes_per_cat: dict[str, int] = {}
    ordered_companies_per_cat: dict[str, int] = {}
    for cat in CATEGORY_DISPLAY_ORDER:
        if cat in changes_per_category:
            ordered_changes_per_cat[cat] = changes_per_category[cat]
            ordered_companies_per_cat[cat] = len(companies_per_category_sets[cat])

    return AnalyzedChanges(
        companies=tuple(summaries),
        unique_companies_count=len(summaries),
        total_field_changes=total_field_changes,
        changes_per_category=ordered_changes_per_cat,
        companies_per_category=ordered_companies_per_cat,
    )
