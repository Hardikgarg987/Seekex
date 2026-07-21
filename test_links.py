"""Test script to inject specific job links into the pipeline."""
import argparse
from db.init_db import get_connection
from ingestion.url_extractor import extract_and_classify

def main():
    parser = argparse.ArgumentParser(description="Inject test links into Seekex.")
    parser.add_argument("urls", nargs="+", help="One or more job URLs to test")
    args = parser.parse_args()

    conn = get_connection("db/job_pipeline.db")
    inserted_count = 0

    print(f"Testing {len(args.urls)} URLs...\n")

    for raw_url in args.urls:
        print(f"URL: {raw_url}")
        
        results = extract_and_classify(raw_url)
        
        if not results:
            print("  -> DROPPED: Not a whitelisted ATS domain")
            continue
            
        for link in results:
            try:
                conn.execute(
                    """
                    INSERT INTO job_links (source, source_name, extracted_url, normalized_url, domain, detected_ats)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        "manual_test",
                        "test_links.py",
                        link["extracted_url"],
                        link["normalized_url"],
                        link["domain"],
                        link["detected_ats"]
                    )
                )
                conn.commit()
                print(f"  -> ACCEPTED: Domain '{link['domain']}', ATS '{link['detected_ats']}'")
                print("  -> INSERTED into database with status='new'")
                inserted_count += 1
            except Exception as e:
                if "UNIQUE constraint failed" in str(e):
                    # If it already exists, reset its status to 'new' so the orchestrator processes it again
                    conn.execute(
                        "UPDATE job_links SET status = 'new', inserted_at = CURRENT_TIMESTAMP WHERE normalized_url = ?",
                        (link["normalized_url"],)
                    )
                    conn.commit()
                    print("  -> ALREADY EXISTS: Reset status to 'new' for re-testing")
                    inserted_count += 1
                else:
                    print(f"  -> ERROR: {e}")

    conn.close()
    print(f"\nDone! {inserted_count} link(s) queued for the orchestrator.")
    print("Run the orchestrator to test the form filling:")
    print("  python -m worker.orchestrator --limit 1")

if __name__ == "__main__":
    main()
