"""Local branded PNG report image generator using Pillow (1600x900)."""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from .change_analyzer import CATEGORY_LABELS
from .report_builder import DailyReport

IMAGE_WIDTH = 1600
IMAGE_HEIGHT = 900

# Modern dark-navy dashboard palette
BG_COLOR = (11, 18, 32)          # #0B1220
CARD_COLOR = (17, 27, 46)        # #111B2E
CARD_BORDER = (34, 51, 84)       # #223354
ACCENT_BLUE = (56, 189, 248)     # #38BDF8
ACCENT_INDIGO = (59, 130, 246)   # #3B82F6
TEXT_WHITE = (248, 250, 252)     # #F8FAFC
TEXT_MUTED = (148, 163, 184)     # #94A3B8
BAR_TRACK = (30, 41, 59)         # #1E293B


def _load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = (
        [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        ]
        if bold
        else [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        ]
    )
    for path in candidates:
        if Path(path).is_file():
            return ImageFont.truetype(path, size=size)
    return ImageFont.load_default()


def _truncate_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    max_width: int,
) -> str:
    if draw.textlength(text, font=font) <= max_width:
        return text
    trimmed = text
    while len(trimmed) > 3 and draw.textlength(trimmed + "...", font=font) > max_width:
        trimmed = trimmed[:-1]
    return trimmed + "..."


def generate_report_image(report: DailyReport, output_path: Path) -> Path:
    """Render a 1600x900 branded PNG summary image from validated report data."""
    if report.is_empty:
        raise ValueError("Cannot generate report image for an empty report.")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGB", (IMAGE_WIDTH, IMAGE_HEIGHT), BG_COLOR)
    draw = ImageDraw.Draw(img)

    font_brand = _load_font(28, bold=True)
    font_title = _load_font(42, bold=True)
    font_sub = _load_font(22, bold=False)
    font_kpi_num = _load_font(54, bold=True)
    font_kpi_lbl = _load_font(20, bold=False)
    font_section = _load_font(24, bold=True)
    font_body = _load_font(20, bold=False)
    font_small = _load_font(18, bold=False)

    # Top accent bar
    draw.rectangle([0, 0, IMAGE_WIDTH, 8], fill=ACCENT_BLUE)

    # Header
    draw.text((64, 40), report.brand_name.upper(), font=font_brand, fill=ACCENT_BLUE)
    draw.text(
        (64, 82),
        "Daily Carrier Data Changes",
        font=font_title,
        fill=TEXT_WHITE,
    )
    draw.text(
        (64, 138),
        f"Reporting Date: {report.report_date_display}  •  Source Scan: {report.parsed_run.scan_date_range}",
        font=font_sub,
        fill=TEXT_MUTED,
    )
    draw.text(
        (IMAGE_WIDTH - 64 - int(draw.textlength(report.brand_website, font=font_sub)), 44),
        report.brand_website,
        font=font_sub,
        fill=ACCENT_BLUE,
    )

    # KPI Row
    kpis = [
        ("AFFECTED COMPANIES", f"{report.analyzed.unique_companies_count:,}"),
        ("DETECTED FIELD CHANGES", f"{report.analyzed.total_field_changes:,}"),
        ("CARRIERS SCANNED", f"{report.parsed_run.carriers_fetched:,}"),
    ]
    card_y = 195
    card_h = 135
    gap = 28
    card_w = (IMAGE_WIDTH - 128 - gap * 2) // 3
    for idx, (label, val) in enumerate(kpis):
        x0 = 64 + idx * (card_w + gap)
        x1 = x0 + card_w
        draw.rounded_rectangle(
            [x0, card_y, x1, card_y + card_h],
            radius=14,
            fill=CARD_COLOR,
            outline=CARD_BORDER,
            width=2,
        )
        draw.text((x0 + 28, card_y + 22), label, font=font_kpi_lbl, fill=TEXT_MUTED)
        draw.text((x0 + 28, card_y + 56), val, font=font_kpi_num, fill=TEXT_WHITE)

    # Lower two-column layout: Left = Category Breakdown, Right = Representative Companies
    panel_y = 362
    panel_h = 448
    left_w = 620
    right_x = 64 + left_w + 28
    right_w = IMAGE_WIDTH - 64 - right_x

    draw.rounded_rectangle(
        [64, panel_y, 64 + left_w, panel_y + panel_h],
        radius=14,
        fill=CARD_COLOR,
        outline=CARD_BORDER,
        width=2,
    )
    draw.text(
        (92, panel_y + 26),
        "Changes by Category",
        font=font_section,
        fill=TEXT_WHITE,
    )

    cat_items = list(report.analyzed.changes_per_category.items())[:6]
    max_count = max((cnt for _, cnt in cat_items), default=1)
    row_y = panel_y + 82
    bar_max_w = left_w - 56
    for cat, count in cat_items:
        label = CATEGORY_LABELS.get(cat, "Other")
        comp_cnt = report.analyzed.companies_per_category.get(cat, 0)
        draw.text((92, row_y), label, font=font_body, fill=TEXT_WHITE)
        stat_str = f"{count:,} changes ({comp_cnt:,} cos.)"
        stat_w = int(draw.textlength(stat_str, font=font_small))
        draw.text((64 + left_w - 28 - stat_w, row_y + 2), stat_str, font=font_small, fill=ACCENT_BLUE)

        bar_y = row_y + 30
        draw.rounded_rectangle(
            [92, bar_y, 92 + bar_max_w, bar_y + 12],
            radius=6,
            fill=BAR_TRACK,
        )
        fill_w = max(12, int(bar_max_w * (count / max_count)))
        draw.rounded_rectangle(
            [92, bar_y, 92 + fill_w, bar_y + 12],
            radius=6,
            fill=ACCENT_INDIGO,
        )
        row_y += 58

    # Right Panel: Representative Companies (strictly non-sensitive)
    draw.rounded_rectangle(
        [right_x, panel_y, right_x + right_w, panel_y + panel_h],
        radius=14,
        fill=CARD_COLOR,
        outline=CARD_BORDER,
        width=2,
    )
    draw.text(
        (right_x + 28, panel_y + 26),
        "Sample Affected Carriers (DOT & Changed Fields)",
        font=font_section,
        fill=TEXT_WHITE,
    )

    sample_companies = report.analyzed.companies[:6]
    comp_y = panel_y + 82
    max_text_w = right_w - 56
    for comp in sample_companies:
        cats = ", ".join(CATEGORY_LABELS.get(c, "Other") for c in comp.categories)
        state_part = f" ({comp.state})" if comp.state else ""
        header_line = _truncate_text(
            draw,
            f"DOT {comp.dot_number}{state_part} — {comp.company_name}",
            font_body,
            max_text_w,
        )
        detail_line = _truncate_text(
            draw,
            f"Changed: {cats}",
            font_small,
            max_text_w,
        )
        draw.text((right_x + 28, comp_y), header_line, font=font_body, fill=TEXT_WHITE)
        draw.text((right_x + 28, comp_y + 26), detail_line, font=font_small, fill=ACCENT_BLUE)
        comp_y += 58

    # Footer
    footer_text = (
        "Public FMCSA carrier record changes only. Updates do not, by themselves, indicate wrongdoing."
    )
    draw.text((64, IMAGE_HEIGHT - 52), footer_text, font=font_small, fill=TEXT_MUTED)
    run_ref = f"Run #{report.source_metadata.run_id}"
    run_w = int(draw.textlength(run_ref, font=font_small))
    draw.text((IMAGE_WIDTH - 64 - run_w, IMAGE_HEIGHT - 52), run_ref, font=font_small, fill=TEXT_MUTED)

    img.save(output_path, format="PNG", optimize=True)
    return output_path
