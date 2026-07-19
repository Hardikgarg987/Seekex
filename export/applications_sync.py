"""Syncs the applications table to a human-readable Excel sheet.

Same model as Phase 1's job_links Excel sync — the database is the
source of truth, this is a read-only mirror. Full re-export each run.

Usage:
    python -m export.applications_sync
"""
import logging
import os
from pathlib import Path

from dotenv import load_dotenv
from openpyxl import Workbook
from openpyxl.styles import Font, Alignment, PatternFill
from openpyxl.utils import get_column_letter

from db.init_db import get_connection

load_dotenv()
logger = logging.getLogger(__name__)

DB_PATH = os.getenv("DB_PATH", "db/job_pipeline.db")
OUTPUT_PATH = os.getenv("APPLICATIONS_EXCEL_PATH", "export/applications.xlsx")

HEADERS = [
    "ID", "Job URL", "Employer", "Job Title", "ATS Type", "Status",
    "Filled Fields", "Unmapped Fields", "Filled At", "Submitted At",
    "Error", "Notes",
]

HEADER_FONT = Font(name="Arial", bold=True, color="FFFFFF")
HEADER_FILL = PatternFill("solid", start_color="1B4332", end_color="1B4332")
BODY_FONT = Font(name="Arial")


def fetch_applications(conn) -> list[dict]:
    """Fetch all applications joined with their job link URLs."""
    rows = conn.execute(
        """
        SELECT a.id, jl.extracted_url, a.employer_name, a.job_title,
               a.ats_type, a.status, a.filled_fields, a.unmapped_fields,
               a.filled_at, a.submitted_at, a.error_log, a.notes
        FROM applications a
        JOIN job_links jl ON a.job_link_id = jl.id
        ORDER BY a.inserted_at DESC
        """
    ).fetchall()
    return [dict(r) for r in rows]


def export_applications(
    db_path: str = DB_PATH,
    output_path: str = OUTPUT_PATH,
) -> int:
    """Export applications table to Excel. Returns row count."""
    conn = get_connection(db_path)
    rows = fetch_applications(conn)
    conn.close()

    wb = Workbook()
    sheet = wb.active
    sheet.title = "Applications"

    # Header row
    sheet.append(HEADERS)
    for col_idx in range(1, len(HEADERS) + 1):
        cell = sheet.cell(row=1, column=col_idx)
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
        cell.alignment = Alignment(horizontal="center", vertical="center")

    # Data rows
    for row in rows:
        # Truncate JSON fields for readability
        filled = row.get("filled_fields") or "{}"
        unmapped = row.get("unmapped_fields") or "[]"

        import json
        try:
            filled_count = len(json.loads(filled))
            filled_display = f"{filled_count} field(s)"
        except Exception:
            filled_display = filled[:100]

        try:
            unmapped_list = json.loads(unmapped)
            unmapped_display = ", ".join(unmapped_list[:5])
            if len(unmapped_list) > 5:
                unmapped_display += f" (+{len(unmapped_list) - 5} more)"
        except Exception:
            unmapped_display = unmapped[:100]

        sheet.append([
            row["id"],
            row["extracted_url"],
            row.get("employer_name") or "",
            row.get("job_title") or "",
            row.get("ats_type") or "unknown",
            row["status"],
            filled_display,
            unmapped_display,
            row.get("filled_at") or "",
            row.get("submitted_at") or "",
            (row.get("error_log") or "")[:200],
            (row.get("notes") or "")[:200],
        ])

    # Style data rows
    for r in range(2, len(rows) + 2):
        for c in range(1, len(HEADERS) + 1):
            sheet.cell(row=r, column=c).font = BODY_FONT

    # Column widths
    widths = [6, 55, 22, 30, 14, 14, 18, 30, 18, 18, 30, 30]
    for i, w in enumerate(widths, start=1):
        sheet.column_dimensions[get_column_letter(i)].width = w

    sheet.freeze_panes = "A2"

    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    wb.save(output_path)
    logger.info("Exported %d application(s) to %s", len(rows), output_path)
    return len(rows)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    count = export_applications()
    print(f"Exported {count} application(s) to {OUTPUT_PATH}")
