import os
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from src.parser.isup import parser
from src.web.app import app
from src.web.auth.auth_dependencies import current_user
from src.web.users.users_models import User


@unittest.skipUnless(os.environ.get("ISUP_TEST_POSTGRES") == "1", "Требуется одноразовый PostgreSQL из scripts/check.sh")
class SnapshotPublicationTests(unittest.TestCase):
    def test_trial_collection_keeps_full_registry_published(self):
        async def fake_source(*, limit, on_project, **kwargs):
            records = [
                {"oks_number": 1001, "name": "Учебный объект 1", "people": [], "organizations": []},
                {"oks_number": 1002, "name": "Учебный объект 2", "edo_error": "Учебный сбой чтения ЭДО"},
            ][:limit]
            for record in records:
                on_project(record)
            return [{"id_oks": record["oks_number"]} for record in records]

        with patch.object(parser, "run_http", side_effect=fake_source):
            with patch("sys.argv", ["isup-monitor", "--http", "--save-db"]):
                parser.main()
            with patch("sys.argv", ["isup-monitor", "--http", "--save-db", "--limit", "1"]):
                parser.main()

        self.addCleanup(app.dependency_overrides.pop, current_user, None)
        app.dependency_overrides[current_user] = lambda: User(role="admin")
        with TestClient(app) as client:
            response = client.get("/api/v1/projects")
            self.assertEqual(response.status_code, 200, response.text)
            registry = response.json()
            self.assertEqual(registry["snapshot"]["status"], "partial")
            self.assertEqual(registry["snapshot"]["coverage"], "full")
            self.assertEqual({row["Номер в ИСУП"] for row in registry["items"]}, {1001, 1002})

            trial_id = registry["snapshot"]["id"] + 1
            response = client.get("/api/v1/projects", params={"snapshot_id": trial_id})
            self.assertEqual(response.status_code, 200, response.text)
            trial = response.json()
            self.assertEqual(trial["snapshot"]["status"], "partial")
            self.assertEqual(trial["snapshot"]["coverage"], "limited")
            self.assertEqual([row["Номер в ИСУП"] for row in trial["items"]], [1001])
