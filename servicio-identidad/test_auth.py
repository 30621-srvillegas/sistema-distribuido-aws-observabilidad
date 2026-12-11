import os
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

import jwt

from app import create_app

TEST_ENV = {
    "JWT_SECRET": "fixture-jwt-solo-para-pruebas-unitarias",
    "JWT_ALGORITHM": "HS256",
    "JWT_EXPIRATION_MINUTES": "15",
    "TEST_ADMIN_USERNAME": "admin_test",
    "TEST_ADMIN_PASSWORD": "fixture-admin-unitaria",
    "TEST_CLIENTE_USERNAME": "cliente_test",
    "TEST_CLIENTE_PASSWORD": "fixture-cliente-unitaria",
}
TEST_SECRET = TEST_ENV["JWT_SECRET"]


class IdentityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch.dict(os.environ, TEST_ENV, clear=True):
            app = create_app()
        app.testing = True
        cls.client = app.test_client()

    def login_as(self, account_role, **extra):
        prefix = f"TEST_{account_role.upper()}"
        return self.client.post("/auth/login", json={
            "username": TEST_ENV[f"{prefix}_USERNAME"],
            "password": TEST_ENV[f"{prefix}_PASSWORD"],
            **extra,
        })

    def assert_login(self, response, role):
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers.get("Cache-Control"), "no-store")
        data = response.get_json()
        self.assertEqual(set(data), {"access_token", "token_type", "expires_in"})
        self.assertEqual(data["token_type"], "Bearer")
        self.assertEqual(data["expires_in"], 900)
        claims = jwt.decode(
            data["access_token"],
            TEST_SECRET,
            algorithms=["HS256"],
            issuer="servicio-identidad",
            audience="api-transacciones",
        )
        self.assertEqual(claims["sub"], TEST_ENV[f"TEST_{role.upper()}_USERNAME"])
        self.assertEqual(claims["role"], role)
        self.assertEqual(claims["exp"] - claims["iat"], 900)

    def signed_token(self, overrides=None, *, remove=(), secret=TEST_SECRET, algorithm="HS256"):
        now = int(datetime.now(timezone.utc).timestamp())
        claims = {
            "sub": TEST_ENV["TEST_CLIENTE_USERNAME"],
            "role": "cliente",
            "iss": "servicio-identidad",
            "aud": "api-transacciones",
            "iat": now,
            "exp": now + 60,
        }
        claims.update(overrides or {})
        for name in remove:
            del claims[name]
        return jwt.encode(claims, secret, algorithm=algorithm)

    def verify(self, token):
        return self.client.get("/auth/verify", headers={"Authorization": f"Bearer {token}"})

    def assert_token_rejected(self, response):
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.headers.get("WWW-Authenticate"), "Bearer")
        self.assertEqual(response.get_json(), {"valid": False, "error": "Token inválido o ausente."})

    def test_admin_login(self):
        self.assert_login(self.login_as("admin"), "admin")

    def test_cliente_login(self):
        self.assert_login(self.login_as("cliente"), "cliente")

    def test_wrong_password(self):
        response = self.login_as("admin", password="credencial-incorrecta")
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.get_json(), {"error": "Credenciales inválidas."})

    def test_unknown_username(self):
        response = self.login_as("cliente", username="usuario_inexistente")
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.get_json(), {"error": "Credenciales inválidas."})

    def test_missing_or_invalid_fields(self):
        bodies = (
            {},
            {"username": "cliente_test"},
            {"password": "campo-de-prueba"},
            {"username": "", "password": "campo-de-prueba"},
            {"username": "   ", "password": "campo-de-prueba"},
            {"username": 4, "password": "campo-de-prueba"},
            {"username": "cliente_test", "password": []},
            {"username": "cliente_test", "password": "   "},
            {"username": "cliente_test", "password": "\ud800"},
            [],
        )
        for index, body in enumerate(bodies):
            with self.subTest(case=index):
                response = self.client.post("/auth/login", json=body)
                self.assertEqual(response.status_code, 400)
                self.assertIn("error", response.get_json())

        response = self.client.post("/auth/login", data="{", content_type="application/json")
        self.assertEqual(response.status_code, 400)

    def test_verify_issued_token(self):
        login = self.login_as("cliente")
        self.assertEqual(login.status_code, 200)
        token = login.get_json()["access_token"]
        response = self.verify(token)
        self.assertEqual(response.status_code, 200)
        claims = jwt.decode(
            token, TEST_SECRET, algorithms=["HS256"], audience="api-transacciones"
        )
        self.assertEqual(response.get_json(), {
            "valid": True,
            "username": TEST_ENV["TEST_CLIENTE_USERNAME"],
            "role": "cliente",
            "exp": claims["exp"],
        })

    def test_missing_token(self):
        self.assert_token_rejected(self.client.get("/auth/verify"))

    def test_invalid_authorization_header(self):
        for header in ("Bearer", "Basic a.b.c", "Bearer a.b.c extra", "Bearer\ta.b.c"):
            with self.subTest(header=header):
                response = self.client.get("/auth/verify", headers={"Authorization": header})
                self.assert_token_rejected(response)

    def test_tampered_token(self):
        prefix, signature = self.signed_token().rsplit(".", 1)
        different = "B" if signature[0] == "A" else "A"
        self.assert_token_rejected(self.verify(f"{prefix}.{different}{signature[1:]}"))

    def test_noncanonical_signature(self):
        prefix, signature = self.signed_token().rsplit(".", 1)
        alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
        alternate = alphabet[alphabet.index(signature[-1]) + 1]
        self.assert_token_rejected(self.verify(f"{prefix}.{signature[:-1]}{alternate}"))

    def test_expired_token(self):
        now = int(datetime.now(timezone.utc).timestamp())
        self.assert_token_rejected(self.verify(self.signed_token({
            "iat": now - 60,
            "exp": now - 1,
        })))

    def test_token_signed_with_another_key(self):
        token = self.signed_token(secret="fixture-otra-firma-para-pruebas-unitarias")
        self.assert_token_rejected(self.verify(token))

    def test_token_with_disallowed_algorithm(self):
        token = self.signed_token(algorithm="HS384", secret=TEST_SECRET * 2)
        self.assert_token_rejected(self.verify(token))

    def test_missing_required_claim(self):
        for claim in ("sub", "role", "iss", "aud", "iat", "exp"):
            with self.subTest(claim=claim):
                self.assert_token_rejected(self.verify(self.signed_token(remove=(claim,))))

    def test_invalid_role(self):
        for role in ("invitado", "admin"):
            with self.subTest(role=role):
                self.assert_token_rejected(self.verify(self.signed_token({"role": role})))

    def test_invalid_issuer(self):
        self.assert_token_rejected(self.verify(self.signed_token({"iss": "otro-servicio"})))

    def test_invalid_audience(self):
        self.assert_token_rejected(self.verify(self.signed_token({"aud": "otra-api"})))

    def test_invalid_subject(self):
        for subject in ("", "desconocido", 12):
            with self.subTest(subject=subject):
                self.assert_token_rejected(self.verify(self.signed_token({"sub": subject})))

    def test_invalid_timestamps(self):
        now = int(datetime.now(timezone.utc).timestamp())
        for index, timestamps in enumerate((
            {"exp": [now + 60]},
            {"exp": str(now + 60)},
            {"iat": True},
            {"iat": now + 30},
        )):
            with self.subTest(case=index):
                self.assert_token_rejected(self.verify(self.signed_token(timestamps)))

    def test_health(self):
        response = self.client.get("/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), {"status": "UP", "service": "servicio-identidad"})

    def test_client_cannot_choose_admin_role(self):
        self.assert_login(self.login_as("cliente", role="admin"), "cliente")


class StartupTests(unittest.TestCase):
    def test_missing_settings(self):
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
            ("JWT_SECRET", "corta"),
            ("JWT_SECRET", "secreto-jwt-de-ejemplo"),
            ("JWT_ALGORITHM", "HS384"),
            ("JWT_EXPIRATION_MINUTES", "0"),
            ("JWT_EXPIRATION_MINUTES", "-1"),
            ("JWT_EXPIRATION_MINUTES", "1.5"),
            ("TEST_ADMIN_USERNAME", TEST_ENV["TEST_CLIENTE_USERNAME"]),
            ("TEST_ADMIN_PASSWORD", "clave-admin-de-ejemplo"),
            ("TEST_CLIENTE_PASSWORD", "clave-cliente-de-ejemplo"),
        ):
            with (
                self.subTest(setting=setting),
                patch.dict(os.environ, {**TEST_ENV, setting: value}, clear=True),
                self.assertRaisesRegex(ValueError, setting),
            ):
                create_app()


if __name__ == "__main__":
    unittest.main()
