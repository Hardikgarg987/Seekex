import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from review.demo import seed


class DemoTest(unittest.TestCase):
    def test_draft_changes_remain_in_an_isolated_database(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "fixture.sqlite")
            seed(path)
            with patch.dict(os.environ, {"DB_PATH": path, "SEEKEX_DEMO": "1"}):
                from review import app as server
                with patch.object(server, "DB_PATH", path), TestClient(server.app) as client:
                    self.assertIn("Cedar Labs", client.get("/").text)
                    edited = client.post("/app/1/edit", data={"field_name": "Name", "field_value": "Pat Sample"})
                    self.assertIn("Pat Sample", edited.text)
                    client.post("/app/1/approve")
                    client.post("/app/2/skip")
                    self.assertEqual(client.get("/stats").json()["by_status"], {"approved": 2, "skipped": 1})
