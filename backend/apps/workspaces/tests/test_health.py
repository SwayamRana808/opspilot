from unittest.mock import patch

from django.db.utils import OperationalError
from django.test import TestCase
from rest_framework.test import APIClient


class HealthEndpointTests(TestCase):
    def setUp(self):
        self.client = APIClient()

    def test_liveness_is_public_and_does_not_require_database(self):
        with patch("config.urls.connections") as connections:
            response = self.client.get("/healthz")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok"})
        connections.__getitem__.assert_not_called()

    def test_readiness_returns_success_when_database_is_available(self):
        response = self.client.get("/readyz")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok", "database": "ok"})

    def test_readiness_returns_safe_unavailable_response_when_database_is_down(self):
        with patch("config.urls.connections") as connections:
            connections.__getitem__.return_value.ensure_connection.side_effect = OperationalError("private detail")
            response = self.client.get("/readyz")

        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json(), {"status": "unavailable"})
        self.assertNotContains(response, "private detail", status_code=503)
