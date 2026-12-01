import unittest

from fastapi.testclient import TestClient

from src.web.app import app


class WebSmokeTests(unittest.TestCase):
    def test_application_starts_and_anonymous_access_is_denied(self):
        with TestClient(app) as client:
            health = client.get("/health")
            self.assertEqual(health.status_code, 200)
            self.assertEqual(health.json(), {"status": "ok"})
            for path in ("/api/v1/projects", "/api/v1/projects/export.xlsx"):
                with self.subTest(path=path):
                    response = client.get(path)
                    self.assertEqual(response.status_code, 401)
