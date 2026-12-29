"""Start a disposable, local review queue without an external account."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from db.init_db import get_connection, init_db


def seed(path):
    init_db(path)
    db = get_connection(path)
    try:
        with db:
            for index, (company, role, status) in enumerate([
                ("Cedar Labs", "Python developer", "needs_review"),
                ("Finch Studio", "Data engineer", "needs_review"),
                ("Fern Systems", "Backend engineer", "approved"),
            ], start=1):
                url = f"https://example.invalid/jobs/{index}"
                job_id = db.execute(
                    "INSERT INTO job_links (source,source_name,extracted_url,normalized_url) VALUES (?,?,?,?)",
                    ("demo", "Example roles", url, url),
                ).lastrowid
                db.execute(
                    "INSERT INTO applications (job_link_id, employer_name, job_title, ats_type, status, filled_fields, unmapped_fields) VALUES (?,?,?,?,?,?,?)",
                    (job_id, company, role, "demo", status,
                     json.dumps({"Name": "Alex Example", "Email": "alex@example.invalid"}),
                     json.dumps(["Preferred start date"] if index == 2 else [])),
                )
    finally:
        db.close()


if __name__ == "__main__":
    import uvicorn

    with TemporaryDirectory(prefix="seekex-demo-") as folder:
        os.environ["SEEKEX_DEMO"] = "1"
        os.environ["DB_PATH"] = str(Path(folder) / "sample.sqlite")
        seed(os.environ["DB_PATH"])
        from review.app import app
        app.state.demo = True
        uvicorn.run(app, host="127.0.0.1", port=8010)
