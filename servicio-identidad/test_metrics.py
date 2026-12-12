import os
import unittest
from unittest.mock import patch

import psycopg
from prometheus_client import CONTENT_TYPE_LATEST
from prometheus_client.parser import text_string_to_metric_families
from werkzeug.security import generate_password_hash

from app import create_app
from test_auth import TEST_ENV

SERVICE = "servicio-identidad"
LOGIN = "/auth/login"
VERIFY = "/auth/verify"
COUNTER = "http_requests_total"
DURATION = "http_request_duration_seconds"
USERNAME = TEST_ENV["TEST_CLIENTE_USERNAME"]
PASSWORD = TEST_ENV["TEST_CLIENTE_PASSWORD"]


class MetricsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.password_hash = generate_password_hash(PASSWORD)

    def setUp(self):
        self.enterContext(patch.dict(os.environ, TEST_ENV, clear=True))
        self.initialize_users = self.enterContext(patch("app.database.initialize_users"))
        self.find_user = self.enterContext(patch("auth.find_user", return_value={
            "role": "cliente",
            "password_hash": self.password_hash,
        }))
        self.is_available = self.enterContext(patch("app.database.is_available", return_value=True))
        self.app = create_app()
        self.app.testing = True
        self.client = self.app.test_client()

    def login(self, password=PASSWORD, path=LOGIN):
        return self.client.post(path, json={"username": USERNAME, "password": password})

    def samples(self, client=None):
        body = (client or self.client).get("/metrics").get_data(as_text=True)
        return [sample for family in text_string_to_metric_families(body) for sample in family.samples]

    def counter(self, method, endpoint, status, client=None):
        labels = {"service": SERVICE, "method": method, "endpoint": endpoint, "status": status}
        values = [
            sample.value for sample in self.samples(client)
            if sample.name == COUNTER and sample.labels == labels
        ]
        self.assertEqual(len(values), 1)
        return values[0]

    def test_metrics_format_and_initial_zero_series(self):
        response = self.client.get("/metrics")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content_type, CONTENT_TYPE_LATEST)
        body = response.get_data(as_text=True)
        self.assertIn("# TYPE http_requests_total counter", body)
        self.assertIn("# TYPE http_request_duration_seconds histogram", body)
        samples = self.samples()
        counters = [sample for sample in samples if sample.name == COUNTER]
        self.assertEqual(len(counters), 7)
        for sample in counters:
            self.assertEqual(set(sample.labels), {"service", "method", "endpoint", "status"})
            self.assertEqual(sample.labels["service"], SERVICE)
        self.assertEqual(
            {(s.labels["method"], s.labels["endpoint"], s.labels["status"]): s.value for s in counters},
            {
                ("POST", LOGIN, "200"): 0,
                ("POST", LOGIN, "400"): 0,
                ("POST", LOGIN, "401"): 0,
                ("POST", LOGIN, "500"): 0,
                ("GET", VERIFY, "200"): 0,
                ("GET", VERIFY, "401"): 0,
                ("GET", VERIFY, "500"): 0,
            },
        )
        self.assertFalse(any(sample.name.startswith(DURATION) for sample in samples))

    def test_login_counts_final_status_once_and_keeps_response(self):
        self.assertEqual(self.counter("POST", LOGIN, "200"), 0)
        success = self.login()
        self.assertEqual(success.status_code, 200)
        self.assertEqual(success.headers["Cache-Control"], "no-store")
        self.assertEqual(set(success.get_json()), {"access_token", "token_type", "expires_in"})
        self.assertEqual(self.counter("POST", LOGIN, "200"), 1)
        failure = self.login(password="credencial-incorrecta")
        self.assertEqual(failure.status_code, 401)
        self.assertEqual(failure.get_json(), {"error": "Credenciales inválidas."})
        self.assertEqual(self.counter("POST", LOGIN, "401"), 1)
        self.assertEqual(self.counter("POST", LOGIN, "200"), 1)
        self.assertEqual(self.client.post(LOGIN, json={}).status_code, 400)
        self.assertEqual(self.counter("POST", LOGIN, "400"), 1)

    def test_verify_counts_valid_missing_and_invalid_tokens(self):
        token = self.login().get_json()["access_token"]
        self.assertEqual(
            self.client.get(VERIFY, headers={"Authorization": f"Bearer {token}"}).status_code, 200
        )
        self.assertEqual(self.counter("GET", VERIFY, "200"), 1)
        for count, headers in enumerate(({}, {"Authorization": "Bearer invalid"}), start=1):
            response = self.client.get(VERIFY, headers=headers)
            self.assertEqual(response.status_code, 401)
            self.assertEqual(response.headers["WWW-Authenticate"], "Bearer")
            self.assertEqual(self.counter("GET", VERIFY, "401"), count)

    def test_database_query_failures_are_counted_for_login_and_verify(self):
        token = self.login().get_json()["access_token"]
        self.find_user.side_effect = psycopg.OperationalError("fallo de prueba")
        self.assertEqual(self.login().status_code, 500)
        response = self.client.get(VERIFY, headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.get_json(), {"error": "No se pudo acceder a los datos de identidad."})
        self.assertEqual(self.counter("POST", LOGIN, "500"), 1)
        self.assertEqual(self.counter("GET", VERIFY, "500"), 1)
        self.assertEqual(self.counter("GET", VERIFY, "200"), 0)

    def test_unexpected_error_handled_by_flask_is_counted(self):
        self.find_user.side_effect = RuntimeError("fallo de prueba")
        with patch.dict(self.app.config, PROPAGATE_EXCEPTIONS=False), self.assertLogs(
            self.app.logger, level="ERROR"
        ):
            response = self.login()
        self.assertEqual(response.status_code, 500)
        self.assertEqual(self.counter("POST", LOGIN, "500"), 1)
        self.assertEqual(self.counter("POST", LOGIN, "200"), 0)

    def test_histogram_records_duration_count_and_every_bucket(self):
        with patch("metricas.perf_counter", side_effect=[0.0, 0.25]):
            self.assertEqual(self.login().status_code, 200)
        labels = {"service": SERVICE, "method": "POST", "endpoint": LOGIN, "status": "200"}
        samples = self.samples()
        summary = {
            sample.name: sample.value for sample in samples
            if sample.labels == labels and sample.name in (DURATION + "_count", DURATION + "_sum")
        }
        self.assertEqual(summary, {DURATION + "_count": 1, DURATION + "_sum": 0.25})
        buckets = {
            float(sample.labels["le"]): sample.value for sample in samples
            if sample.name == DURATION + "_bucket"
        }
        thresholds = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2, 3, 4, 5, 10, float("inf"))
        self.assertEqual(buckets, {threshold: int(threshold >= 0.25) for threshold in thresholds})

    def test_scrapes_health_and_routes_outside_allowlist_do_not_change_metrics(self):
        with self.app.app_context():
            self.assertEqual(self.client.get(VERIFY).status_code, 401)
            initial = self.client.get("/metrics").data
            self.assertEqual(self.client.get("/health").status_code, 200)
            self.is_available.return_value = False
            self.assertEqual(self.client.get("/health").status_code, 503)
            self.assertEqual(self.client.get("/ruta-desconocida").status_code, 404)
            self.assertEqual(self.client.head(VERIFY).status_code, 401)
            self.assertEqual(self.client.get("/metrics").data, initial)
            self.assertEqual(self.client.get("/metrics").data, initial)

    def test_metrics_do_not_access_database_or_expose_secrets(self):
        token = self.login(path=f"{LOGIN}?valor=parametro-privado").get_json()["access_token"]
        self.initialize_users.reset_mock()
        self.find_user.reset_mock()
        self.is_available.side_effect = AssertionError("El scrape no debe consultar PostgreSQL")
        response = self.client.get("/metrics")
        self.assertEqual(response.status_code, 200)
        self.initialize_users.assert_not_called()
        self.find_user.assert_not_called()
        self.is_available.assert_not_called()
        self.assertEqual(self.counter("POST", LOGIN, "200"), 1)
        body = response.get_data(as_text=True)
        for sensitive in (
            token, USERNAME, PASSWORD, self.password_hash, TEST_ENV["JWT_SECRET"],
            TEST_ENV["DB_PASSWORD"], "parametro-privado", "127.0.0.1",
        ):
            self.assertTrue(sensitive not in body, "La exposición contiene un valor sensible")

    def test_application_instances_use_independent_registries(self):
        second = create_app().test_client()
        self.assertEqual(self.login().status_code, 200)
        self.assertEqual(self.counter("POST", LOGIN, "200"), 1)
        self.assertEqual(self.counter("POST", LOGIN, "200", client=second), 0)
