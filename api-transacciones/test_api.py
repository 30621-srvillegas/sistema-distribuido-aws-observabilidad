import os
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import ANY, patch
from uuid import UUID

import jwt
import psycopg

from app import create_app

TEST_ENV = {
    "JWT_SECRET": "fixture-jwt-para-pruebas-de-transacciones",
    "JWT_ALGORITHM": "HS256",
    "TEST_ADMIN_USERNAME": "admin_transacciones_test",
    "TEST_CLIENTE_USERNAME": "cliente_transacciones_test",
    "DB_HOST": "postgres_test",
    "DB_PORT": "5432",
    "DB_NAME": "transacciones_test",
    "DB_USER": "transacciones_test",
    "DB_PASSWORD": "fixture-transacciones-db",
}
TEST_SECRET = TEST_ENV["JWT_SECRET"]
PAGO = {"monto": 50.25, "moneda": "USD"}


class TransactionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch.dict(os.environ, TEST_ENV, clear=True):
            app = create_app()
        app.testing = True
        cls.client = app.test_client()

    def setUp(self):
        self.insert_transaction = self.enterContext(patch("app.database.insert_transaction"))
        self.is_available = self.enterContext(patch("app.database.is_available", return_value=True))

    def signed_token(
        self, role="cliente", *, overrides=None, remove=(), secret=TEST_SECRET, algorithm="HS256"
    ):
        now = int(datetime.now(timezone.utc).timestamp())
        claims = {
            "sub": TEST_ENV[f"TEST_{role.upper()}_USERNAME"],
            "role": role,
            "iss": "servicio-identidad",
            "aud": "api-transacciones",
            "iat": now,
            "exp": now + 60,
        }
        claims.update(overrides or {})
        for claim in remove:
            del claims[claim]
        return jwt.encode(claims, secret, algorithm=algorithm)

    def bearer(self, token):
        return {"Authorization": f"Bearer {token}"}

    def assert_unauthorized(self, response):
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.get_json(), {"error": "Token inválido o ausente."})
        self.assertEqual(response.headers.get("WWW-Authenticate"), "Bearer")
        self.insert_transaction.assert_not_called()

    def assert_rejected_token(self, token):
        response = self.client.post("/api/pagos", json=PAGO, headers=self.bearer(token))
        self.assert_unauthorized(response)

    def assert_successful_payment(self, role):
        headers = self.bearer(self.signed_token(role))
        response = self.client.post(
            "/api/pagos", json={**PAGO, "usuario": "ignorado"}, headers=headers
        )
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertEqual(data["mensaje"], "Pago simulado exitoso.")
        self.assertEqual(data["usuario"], TEST_ENV[f"TEST_{role.upper()}_USERNAME"])
        self.assertEqual(data["monto"], PAGO["monto"])
        self.assertIsInstance(data["monto"], (int, float))
        self.assertEqual(data["moneda"], PAGO["moneda"])
        transaction_id = UUID(data["id_transaccion"])
        date = datetime.fromisoformat(data["fecha"])
        self.assertEqual(transaction_id.version, 4)
        self.assertEqual(date.utcoffset(), timedelta(0))
        self.insert_transaction.assert_called_once_with(
            ANY, transaction_id, data["usuario"], Decimal("50.25"), "USD", date
        )

    def test_admin_payment(self):
        self.assert_successful_payment("admin")

    def test_client_payment(self):
        self.assert_successful_payment("cliente")

    def test_payment_without_token(self):
        self.assert_unauthorized(self.client.post("/api/pagos", json=PAGO))

    def test_authentication_precedes_validation_of_payment_body(self):
        response = self.client.post("/api/pagos", data="{", content_type="application/json")
        self.assert_unauthorized(response)

    def test_tampered_token(self):
        prefix, signature = self.signed_token().rsplit(".", 1)
        different = "B" if signature[0] == "A" else "A"
        self.assert_rejected_token(f"{prefix}.{different}{signature[1:]}")

    def test_signature_must_be_canonical(self):
        prefix, signature = self.signed_token().rsplit(".", 1)
        alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
        alternate = alphabet[alphabet.index(signature[-1]) + 1]
        self.assert_rejected_token(f"{prefix}.{signature[:-1]}{alternate}")

    def test_expired_token(self):
        now = int(datetime.now(timezone.utc).timestamp())
        self.assert_rejected_token(self.signed_token(overrides={"iat": now - 60, "exp": now - 1}))

    def test_wrong_signing_key(self):
        self.assert_rejected_token(self.signed_token(secret="fixture-alternativa-de-transacciones"))

    def test_disallowed_algorithm(self):
        self.assert_rejected_token(self.signed_token(secret=TEST_SECRET * 2, algorithm="HS384"))

    def test_wrong_issuer(self):
        self.assert_rejected_token(self.signed_token(overrides={"iss": "otro-emisor"}))

    def test_wrong_audience(self):
        for audience in ("otra-api", ["api-transacciones"]):
            with self.subTest(audience=audience):
                self.assert_rejected_token(self.signed_token(overrides={"aud": audience}))

    def test_missing_required_claim(self):
        for claim in ("sub", "role", "iss", "aud", "iat", "exp"):
            with self.subTest(claim=claim):
                self.assert_rejected_token(self.signed_token(remove=(claim,)))

    def test_invalid_role_or_username_role_mismatch(self):
        for role in ("invitado", "admin"):
            with self.subTest(role=role):
                self.assert_rejected_token(self.signed_token(overrides={"role": role}))

    def test_invalid_username(self):
        for subject in ("", " desconocido ", "desconocido", 123):
            with self.subTest(subject=subject):
                self.assert_rejected_token(self.signed_token(overrides={"sub": subject}))

    def test_invalid_timestamps(self):
        now = int(datetime.now(timezone.utc).timestamp())
        cases = (
            {"iat": True},
            {"iat": now + 30, "exp": now + 10},
            {"exp": str(now + 60)},
            {"exp": [now + 60]},
        )
        for index, overrides in enumerate(cases):
            with self.subTest(case=index):
                self.assert_rejected_token(self.signed_token(overrides=overrides))

    def test_invalid_authorization_header(self):
        for header in ("Bearer", "Basic a.b.c", "Bearer a.b.c extra", "Bearer\ta.b.c", "Bearer a.b.c"):
            with self.subTest(header=header):
                response = self.client.post(
                    "/api/pagos", json=PAGO, headers={"Authorization": header}
                )
                self.assert_unauthorized(response)

    def test_client_cannot_trigger_simulated_error(self):
        response = self.client.get("/api/error", headers=self.bearer(self.signed_token()))
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.get_json(), {"error": "Permisos insuficientes."})
        self.assertNotIn("WWW-Authenticate", response.headers)
        self.insert_transaction.assert_not_called()

    def test_admin_triggers_simulated_error(self):
        response = self.client.get("/api/error", headers=self.bearer(self.signed_token("admin")))
        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.get_json(), {
            "error": "Fallo simulado de conexión con la pasarela de pagos.",
        })
        self.insert_transaction.assert_not_called()

    def test_simulated_error_without_token(self):
        self.assert_unauthorized(self.client.get("/api/error"))

    def test_payment_rejects_invalid_amounts(self):
        headers = self.bearer(self.signed_token())
        amounts = (-1, 0, True, False, "50", None, float("inf"), float("-inf"), float("nan"))
        for monto in amounts:
            with self.subTest(monto=monto):
                response = self.client.post(
                    "/api/pagos", json={"monto": monto, "moneda": "USD"}, headers=headers
                )
                self.assertEqual(response.status_code, 400)
                self.assertIn("error", response.get_json())
        self.insert_transaction.assert_not_called()

    def test_payment_rejects_amounts_outside_numeric_precision(self):
        headers = self.bearer(self.signed_token())
        for amount in ("10000000000", "9999999999.991", "1.001", "50.2500000000000000001", "1e-400"):
            with self.subTest(amount=amount):
                response = self.client.post(
                    "/api/pagos",
                    data=f'{{"monto":{amount},"moneda":"USD"}}',
                    content_type="application/json",
                    headers=headers,
                )
                self.assertEqual(response.status_code, 400)
        self.insert_transaction.assert_not_called()

    def test_payment_accepts_maximum_with_trailing_zeroes(self):
        response = self.client.post(
            "/api/pagos",
            data='{"monto":9999999999.99000,"moneda":"USD"}',
            content_type="application/json",
            headers=self.bearer(self.signed_token()),
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["monto"], 9999999999.99)
        stored = self.insert_transaction.call_args.args[3]
        self.assertEqual(str(stored), "9999999999.99")

    def test_payment_persistence_failure_is_generic(self):
        self.insert_transaction.side_effect = psycopg.OperationalError("detalle interno ficticio")
        response = self.client.post(
            "/api/pagos", json=PAGO, headers=self.bearer(self.signed_token())
        )
        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.get_json(), {"error": "No se pudo registrar la transacción."})

    def test_payment_rejects_invalid_json(self):
        headers = self.bearer(self.signed_token())
        for body in ("{", "null", "[]", '"texto"', "{}"):
            with self.subTest(body=body):
                response = self.client.post(
                    "/api/pagos", data=body, content_type="application/json", headers=headers
                )
                self.assertEqual(response.status_code, 400)
                self.assertIn("error", response.get_json())
        self.insert_transaction.assert_not_called()

    def test_payment_rejects_unsupported_currency(self):
        headers = self.bearer(self.signed_token())
        for moneda in ("EUR", "usd", None, []):
            with self.subTest(moneda=moneda):
                response = self.client.post(
                    "/api/pagos", json={**PAGO, "moneda": moneda}, headers=headers
                )
                self.assertEqual(response.status_code, 400)
                self.assertIn("error", response.get_json())
        self.insert_transaction.assert_not_called()

    def test_both_roles_can_request_slow_response(self):
        for role in ("admin", "cliente"):
            with self.subTest(role=role), patch("app.time.sleep") as sleep:
                response = self.client.get("/api/lento", headers=self.bearer(self.signed_token(role)))
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.get_json(), {"mensaje": "Respuesta lenta simulada."})
                sleep.assert_called_once_with(3)
        self.insert_transaction.assert_not_called()

    def test_slow_response_without_token_does_not_wait(self):
        with patch("app.time.sleep") as sleep:
            self.assert_unauthorized(self.client.get("/api/lento"))
            sleep.assert_not_called()

    def test_health(self):
        response = self.client.get("/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), {"status": "UP", "service": "api-transacciones"})
        self.is_available.assert_called_once()

    def test_health_when_postgres_is_down(self):
        self.is_available.return_value = False
        response = self.client.get("/health")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.get_json(), {"status": "DOWN", "service": "api-transacciones"})


class StartupTests(unittest.TestCase):
    def test_missing_required_settings(self):
        for setting in TEST_ENV:
            env = TEST_ENV.copy()
            del env[setting]
            with (
                self.subTest(setting=setting),
                patch.dict(os.environ, env, clear=True),
                self.assertRaisesRegex(ValueError, setting),
            ):
                create_app()

    def test_invalid_settings(self):
        for setting, value in (
            ("JWT_SECRET", "   "),
            ("JWT_SECRET", "corta"),
            ("JWT_SECRET", "secreto-jwt-de-ejemplo"),
            ("JWT_ALGORITHM", "HS384"),
            ("TEST_ADMIN_USERNAME", TEST_ENV["TEST_CLIENTE_USERNAME"]),
            ("TEST_CLIENTE_USERNAME", " nombre "),
            ("TEST_CLIENTE_USERNAME", "a" * 101),
            ("DB_PORT", "0"),
            ("DB_PORT", "65536"),
            ("DB_PORT", "texto"),
        ):
            with (
                self.subTest(setting=setting),
                patch.dict(os.environ, {**TEST_ENV, setting: value}, clear=True),
                self.assertRaisesRegex(ValueError, setting),
            ):
                create_app()


if __name__ == "__main__":
    unittest.main()
