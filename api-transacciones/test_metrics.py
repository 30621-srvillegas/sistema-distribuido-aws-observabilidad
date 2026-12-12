import os
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

import jwt
import psycopg
from prometheus_client import CONTENT_TYPE_LATEST
from prometheus_client.parser import text_string_to_metric_families

from app import create_app
from test_api import PAGO, TEST_ENV

SERVICE = "api-transacciones"
PAY = "/api/pagos"
ERROR = "/api/error"
SLOW = "/api/lento"
COUNTER = "http_requests_total"
DURATION = "http_request_duration_seconds"


class MetricsTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, TEST_ENV, clear=True))
        self.insert_transaction = self.enterContext(patch("app.database.insert_transaction"))
        self.is_available = self.enterContext(patch("app.database.is_available", return_value=True))
        self.app = create_app()
        self.app.testing = True
        self.client = self.app.test_client()

    def bearer(self, role="cliente", expires_in=60):
        now = int(datetime.now(timezone.utc).timestamp())
        token = jwt.encode(
            {
                "sub": TEST_ENV[f"TEST_{role.upper()}_USERNAME"],
                "role": role,
                "iss": "servicio-identidad",
                "aud": SERVICE,
                "iat": now - 60,
                "exp": now + expires_in,
            },
            TEST_ENV["JWT_SECRET"],
            algorithm="HS256",
        )
        return {"Authorization": f"Bearer {token}"}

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
        self.assertEqual(len(counters), 12)
        for sample in counters:
            self.assertEqual(set(sample.labels), {"service", "method", "endpoint", "status"})
            self.assertEqual(sample.labels["service"], SERVICE)
        self.assertEqual(
            {(s.labels["method"], s.labels["endpoint"], s.labels["status"]): s.value for s in counters},
            {
                ("POST", PAY, "200"): 0,
                ("POST", PAY, "400"): 0,
                ("POST", PAY, "401"): 0,
                ("POST", PAY, "403"): 0,
                ("POST", PAY, "500"): 0,
                ("GET", ERROR, "401"): 0,
                ("GET", ERROR, "403"): 0,
                ("GET", ERROR, "500"): 0,
                ("GET", SLOW, "200"): 0,
                ("GET", SLOW, "401"): 0,
                ("GET", SLOW, "403"): 0,
                ("GET", SLOW, "500"): 0,
            },
        )
        self.assertFalse(any(sample.name.startswith(DURATION) for sample in samples))

    def test_payment_counts_success_and_invalid_amount_once(self):
        headers = self.bearer()
        response = self.client.post(PAY, json=PAGO, headers=headers)
        self.assertEqual(response.status_code, 200)
        body = response.get_json()
        self.assertEqual(set(body), {"mensaje", "id_transaccion", "monto", "moneda", "usuario", "fecha"})
        self.assertEqual(body["monto"], PAGO["monto"])
        self.assertEqual(body["usuario"], TEST_ENV["TEST_CLIENTE_USERNAME"])
        self.insert_transaction.assert_called_once()
        self.assertEqual(self.counter("POST", PAY, "200"), 1)

        invalid = self.client.post(PAY, json={**PAGO, "monto": 0}, headers=headers)
        self.assertEqual(invalid.status_code, 400)
        self.assertEqual(self.counter("POST", PAY, "400"), 1)
        self.assertEqual(self.counter("POST", PAY, "200"), 1)
        self.insert_transaction.assert_called_once()

    def test_missing_and_expired_tokens_are_counted_as_401(self):
        for count, headers in enumerate(({}, self.bearer(expires_in=-1)), start=1):
            response = self.client.post(PAY, json=PAGO, headers=headers)
            self.assertEqual(response.status_code, 401)
            self.assertEqual(response.headers["WWW-Authenticate"], "Bearer")
            self.assertEqual(self.counter("POST", PAY, "401"), count)
        self.insert_transaction.assert_not_called()

    def test_simulation_counts_403_and_500_by_role(self):
        forbidden = self.client.get(ERROR, headers=self.bearer("cliente"))
        self.assertEqual(forbidden.status_code, 403)
        self.assertEqual(forbidden.get_json(), {"error": "Permisos insuficientes."})
        error = self.client.get(ERROR, headers=self.bearer("admin"))
        self.assertEqual(error.status_code, 500)
        self.assertEqual(error.get_json(), {
            "error": "Fallo simulado de conexión con la pasarela de pagos.",
        })
        self.assertEqual(self.counter("GET", ERROR, "403"), 1)
        self.assertEqual(self.counter("GET", ERROR, "500"), 1)
        self.insert_transaction.assert_not_called()

    def test_persistence_failure_counts_500_without_counting_200(self):
        self.insert_transaction.side_effect = psycopg.OperationalError("fallo de prueba")
        response = self.client.post(PAY, json=PAGO, headers=self.bearer())
        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.get_json(), {"error": "No se pudo registrar la transacción."})
        self.assertEqual(self.counter("POST", PAY, "500"), 1)
        self.assertEqual(self.counter("POST", PAY, "200"), 0)

    def test_unexpected_error_handled_by_flask_is_counted(self):
        self.insert_transaction.side_effect = RuntimeError("fallo de prueba")
        with patch.dict(self.app.config, PROPAGATE_EXCEPTIONS=False), self.assertLogs(
            self.app.logger, level="ERROR"
        ):
            response = self.client.post(PAY, json=PAGO, headers=self.bearer())
        self.assertEqual(response.status_code, 500)
        self.assertEqual(self.counter("POST", PAY, "500"), 1)
        self.assertEqual(self.counter("POST", PAY, "200"), 0)

    def test_slow_response_duration_reaches_expected_buckets(self):
        with patch("app.time.sleep") as sleep, patch(
            "metricas.perf_counter", side_effect=[7.0, 10.25]
        ):
            response = self.client.get(SLOW, headers=self.bearer())
        sleep.assert_called_once_with(3)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.counter("GET", SLOW, "200"), 1)
        labels = {"service": SERVICE, "method": "GET", "endpoint": SLOW, "status": "200"}
        samples = self.samples()
        summary = {
            sample.name: sample.value for sample in samples
            if sample.labels == labels and sample.name in (DURATION + "_count", DURATION + "_sum")
        }
        self.assertEqual(summary, {DURATION + "_count": 1, DURATION + "_sum": 3.25})
        buckets = {
            float(sample.labels["le"]): sample.value for sample in samples
            if sample.name == DURATION + "_bucket"
        }
        self.assertEqual(buckets[3.0], 0)
        self.assertEqual(buckets[4.0], 1)
        self.assertEqual(buckets[float("inf")], 1)

    def test_scrapes_health_and_routes_outside_allowlist_do_not_change_metrics(self):
        self.assertEqual(self.client.get(ERROR).status_code, 401)
        initial = self.client.get("/metrics").data
        self.assertEqual(self.client.get("/health").status_code, 200)
        self.is_available.return_value = False
        self.assertEqual(self.client.get("/health").status_code, 503)
        self.assertEqual(self.client.get("/ruta-desconocida").status_code, 404)
        self.assertEqual(self.client.get(PAY).status_code, 405)
        self.assertEqual(self.client.get("/metrics").data, initial)
        self.assertEqual(self.client.get("/metrics").data, initial)

    def test_metrics_do_not_access_database_or_expose_payment_data(self):
        headers = self.bearer()
        payment = self.client.post(f"{PAY}?valor=parametro-privado", json=PAGO, headers=headers)
        self.assertEqual(payment.status_code, 200)
        self.insert_transaction.reset_mock()
        self.is_available.side_effect = AssertionError("El scrape no debe consultar PostgreSQL")
        response = self.client.get("/metrics")
        self.assertEqual(response.status_code, 200)
        self.insert_transaction.assert_not_called()
        self.is_available.assert_not_called()
        self.assertEqual(self.counter("POST", PAY, "200"), 1)
        body = response.get_data(as_text=True)
        for sensitive in (
            payment.get_json()["id_transaccion"], TEST_ENV["TEST_CLIENTE_USERNAME"],
            headers["Authorization"].split()[1], TEST_ENV["JWT_SECRET"], TEST_ENV["DB_PASSWORD"],
            "parametro-privado", "127.0.0.1",
        ):
            self.assertTrue(sensitive not in body, "La exposición contiene un valor sensible")
        self.assertFalse(any(str(PAGO["monto"]) in sample.labels.values() for sample in self.samples()))

    def test_application_instances_use_independent_registries(self):
        second = create_app().test_client()
        self.assertEqual(self.client.get(ERROR).status_code, 401)
        self.assertEqual(self.counter("GET", ERROR, "401"), 1)
        self.assertEqual(self.counter("GET", ERROR, "401", client=second), 0)
