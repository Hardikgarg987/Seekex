"""Review Queue — minimal FastAPI application for reviewing filled
applications before submission.

Usage:
    python -m review.app
    # Opens at http://127.0.0.1:8000

Endpoints:
    GET  /              Dashboard — list all applications with status filters
    GET  /app/{id}      View one application: filled fields, screenshot
    POST /app/{id}/approve   Approve for manual submission
    POST /app/{id}/skip      Mark as skipped → agent ignores it
    POST /app/{id}/edit      Update a field value before approving
    GET  /stats         Simple stats
"""
import json
import logging
import os
from datetime import datetime

from dotenv import load_dotenv
from fastapi import FastAPI, Request, Form, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pathlib import Path

from db.init_db import get_connection, init_db

load_dotenv()
logger = logging.getLogger(__name__)

DB_PATH = os.getenv("DB_PATH", "db/job_pipeline.db")
HOST = os.getenv("REVIEW_HOST", "127.0.0.1")
PORT = int(os.getenv("REVIEW_PORT", "8000"))

app = FastAPI(title="Seekex Review Queue", version="0.1.0")

# Static files and templates
REVIEW_DIR = Path(__file__).parent
app.mount("/static", StaticFiles(directory=REVIEW_DIR / "static"), name="static")
templates = Jinja2Templates(directory=REVIEW_DIR / "templates")

# Mount screenshots directory for serving images
SCREENSHOTS_DIR = os.getenv("SCREENSHOTS_DIR", "screenshots")
if not os.getenv("SEEKEX_DEMO") and Path(SCREENSHOTS_DIR).is_dir():
    app.mount("/screenshots", StaticFiles(directory=SCREENSHOTS_DIR), name="screenshots")


def get_db():
    return get_connection(DB_PATH)


# ── Routes ────────────────────────────────────────────────────────────


@app.get("/", response_class=HTMLResponse)
async def dashboard(request: Request, status: str = ""):
    """Dashboard — list all applications with optional status filter."""
    conn = get_db()

    if status:
        rows = conn.execute(
            """SELECT a.*, jl.extracted_url, jl.source_name
               FROM applications a
               JOIN job_links jl ON a.job_link_id = jl.id
               WHERE a.status = ?
               ORDER BY a.inserted_at DESC""",
            (status,),
        ).fetchall()
    else:
        rows = conn.execute(
            """SELECT a.*, jl.extracted_url, jl.source_name
               FROM applications a
               JOIN job_links jl ON a.job_link_id = jl.id
               ORDER BY a.inserted_at DESC"""
        ).fetchall()

    applications = []
    for row in rows:
        app_dict = dict(row)
        # Parse JSON fields for display
        app_dict["filled_count"] = len(json.loads(app_dict.get("filled_fields") or "{}"))
        app_dict["unmapped_count"] = len(json.loads(app_dict.get("unmapped_fields") or "[]"))
        applications.append(app_dict)

    # Get status counts for filter buttons
    counts = {}
    for r in conn.execute(
        "SELECT status, COUNT(*) as cnt FROM applications GROUP BY status"
    ).fetchall():
        counts[r["status"]] = r["cnt"]

    conn.close()

    return templates.TemplateResponse(request=request, name="dashboard.html", context={
        "request": request,
        "applications": applications,
        "status_filter": status,
        "status_counts": counts,
        "total": sum(counts.values()),
    })


@app.get("/app/{app_id}", response_class=HTMLResponse)
async def app_detail(request: Request, app_id: int):
    """View a single application's details."""
    conn = get_db()
    row = conn.execute(
        """SELECT a.*, jl.extracted_url, jl.source_name, jl.raw_message
           FROM applications a
           JOIN job_links jl ON a.job_link_id = jl.id
           WHERE a.id = ?""",
        (app_id,),
    ).fetchone()
    conn.close()

    if not row:
        raise HTTPException(404, "Application not found")

    app_dict = dict(row)
    app_dict["filled_fields_parsed"] = json.loads(app_dict.get("filled_fields") or "{}")
    app_dict["unmapped_fields_parsed"] = json.loads(app_dict.get("unmapped_fields") or "[]")

    # Make screenshot path relative for serving
    screenshot = app_dict.get("screenshot_path", "")
    if screenshot:
        app_dict["screenshot_url"] = f"/screenshots/{Path(screenshot).name}"

    return templates.TemplateResponse(request=request, name="detail.html", context={
        "request": request,
        "app": app_dict,
    })


@app.post("/app/{app_id}/approve")
async def approve_app(app_id: int):
    """Record approval for manual submission."""
    conn = get_db()
    conn.execute(
        "UPDATE applications SET status = 'approved', reviewed_at = CURRENT_TIMESTAMP WHERE id = ?",
        (app_id,),
    )
    conn.commit()
    conn.close()
    logger.info("Application %d approved", app_id)
    return RedirectResponse(url="/", status_code=303)


@app.post("/app/{app_id}/skip")
async def skip_app(app_id: int):
    """Mark application as skipped."""
    conn = get_db()
    conn.execute(
        "UPDATE applications SET status = 'skipped', reviewed_at = CURRENT_TIMESTAMP WHERE id = ?",
        (app_id,),
    )
    conn.execute(
        """UPDATE job_links SET status = 'skipped'
           WHERE id = (SELECT job_link_id FROM applications WHERE id = ?)""",
        (app_id,),
    )
    conn.commit()
    conn.close()
    logger.info("Application %d skipped", app_id)
    return RedirectResponse(url="/", status_code=303)


@app.post("/app/{app_id}/edit")
async def edit_field(app_id: int, field_name: str = Form(...), field_value: str = Form(...)):
    """Update a specific filled field value."""
    conn = get_db()
    row = conn.execute(
        "SELECT filled_fields FROM applications WHERE id = ?", (app_id,)
    ).fetchone()

    if not row:
        raise HTTPException(404, "Application not found")

    fields = json.loads(row["filled_fields"] or "{}")
    fields[field_name] = field_value

    conn.execute(
        "UPDATE applications SET filled_fields = ? WHERE id = ?",
        (json.dumps(fields), app_id),
    )
    conn.commit()
    conn.close()

    logger.info("Application %d: updated field '%s'", app_id, field_name)
    return RedirectResponse(url=f"/app/{app_id}", status_code=303)


@app.post("/app/{app_id}/notes")
async def update_notes(app_id: int, notes: str = Form(...)):
    """Update application notes."""
    conn = get_db()
    conn.execute(
        "UPDATE applications SET notes = ? WHERE id = ?", (notes, app_id)
    )
    conn.commit()
    conn.close()
    return RedirectResponse(url=f"/app/{app_id}", status_code=303)


@app.get("/stats")
async def stats(request: Request):
    """Simple stats page."""
    conn = get_db()
    stats_data = {}

    # By status
    for r in conn.execute(
        "SELECT status, COUNT(*) as cnt FROM applications GROUP BY status"
    ).fetchall():
        stats_data[r["status"]] = r["cnt"]

    # By ATS type
    ats_stats = {}
    for r in conn.execute(
        "SELECT ats_type, COUNT(*) as cnt FROM applications GROUP BY ats_type"
    ).fetchall():
        ats_stats[r["ats_type"] or "unknown"] = r["cnt"]

    conn.close()

    return {
        "total": sum(stats_data.values()),
        "by_status": stats_data,
        "by_ats_type": ats_stats,
    }


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    init_db(DB_PATH)
    import uvicorn
    uvicorn.run(app, host=HOST, port=PORT)
