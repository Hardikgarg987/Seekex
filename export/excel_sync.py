"""Syncs the job_links table to a human-readable Excel sheet.

The database is the source of truth; this script does a full re-export
each time it runs (safe/simple for Phase 1 volumes). Phase 2 will read
`status` from this same DB, not from manual sheet edits, so editing the
sheet by hand does not affect pipeline state -- it's an output mirror.
"""
import logging
import os
from pathlib import Path

logger = logging.getLogger(__name__)

from dotenv import load_dotenv
from openpyxl import Workbook
from openpyxl.styles import Font, Alignment, PatternFill
from openpyxl.utils import get_column_letter

from db.init_db import get_connection

load_dotenv()
DB_PATH = os.getenv("DB_PATH", "db/job_pipeline.db")
EXCEL_OUTPUT_PATH = os.getenv("EXCEL_OUTPUT_PATH", "export/job_links.xlsx")

HEADERS = [
    "Source", "Group", "Posted At", "Job URL", "Domain",
    "Detected ATS", "Job Title", "Status", "Filter Reason", "Raw Message",
]

HEADER_FONT = Font(name="Arial", bold=True, color="FFFFFF")
HEADER_FILL = PatternFill("solid", start_color="2F5496", end_color="2F5496")
BODY_FONT = Font(name="Arial")


def fetch_rows(conn) -> list[dict]:
    cursor = conn.execute(
        """
        SELECT source, source_name, posted_at, normalized_url, domain,
               detected_ats, job_title, status, filter_reason, raw_message
        FROM job_links
        ORDER BY inserted_at DESC
        """
    )
    return [dict(row) for row in cursor.fetchall()]


def export_to_excel(db_path: str = DB_PATH, output_path: str = EXCEL_OUTPUT_PATH) -> int:
    conn = get_connection(db_path)
    rows = fetch_rows(conn)
    conn.close()

    wb = Workbook()
    sheet = wb.active
    sheet.title = "Job Links"

    sheet.append(HEADERS)
    for col_idx in range(1, len(HEADERS) + 1):
        cell = sheet.cell(row=1, column=col_idx)
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
        cell.alignment = Alignment(horizontal="center", vertical="center")

    for row in rows:
        sheet.append([
            row["source"],
            row["source_name"],
            row["posted_at"],
            row["normalized_url"],
            row["domain"],
            row["detected_ats"],
            row.get("job_title") or "",
            row["status"],
            row.get("filter_reason") or "",
            (row["raw_message"] or "")[:500],
        ])

    for r in range(2, len(rows) + 2):
        for c in range(1, len(HEADERS) + 1):
            sheet.cell(row=r, column=c).font = BODY_FONT

    widths = [14, 22, 18, 55, 26, 14, 30, 12, 30, 60]
    for i, w in enumerate(widths, start=1):
        sheet.column_dimensions[get_column_letter(i)].width = w

    sheet.freeze_panes = "A2"

    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    wb.save(output_path)
    return len(rows)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    count = export_to_excel()
    logger.info("Exported %d row(s) to %s", count, EXCEL_OUTPUT_PATH)
