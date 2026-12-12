import unittest
from unittest.mock import patch

import psycopg

import database

SETTINGS = {
    "host": "postgres_test",
    "port": 5432,
    "dbname": "identidad_test",
    "user": "identidad_test",
    "password": "fixture-para-pruebas-de-conexion",
}
ACCOUNTS = (
    ("admin_test", "fixture-admin", "admin"),
    ("cliente_test", "fixture-cliente", "cliente"),
)


class DatabaseTests(unittest.TestCase):
    def setUp(self):
        self.connect = self.enterContext(patch("database.connect"))
        self.connection = self.connect.return_value.__enter__.return_value
        self.cursor = self.connection.cursor.return_value.__enter__.return_value

    def test_initialize_users_in_one_transaction_without_updating_rows(self):
        self.cursor.fetchone.side_effect = [("admin",), ("cliente",)]
        with patch("database.generate_password_hash", side_effect=["hash_admin", "hash_cliente"]):
            database.initialize_users(SETTINGS, ACCOUNTS)

        self.connect.assert_called_once_with(SETTINGS)
        calls = self.cursor.execute.call_args_list
        self.assertEqual(len(calls), 4)
        self.assertIn("ON CONFLICT (username) DO NOTHING", calls[0].args[0])
        self.assertEqual(calls[0].args[1], ("admin_test", "hash_admin", "admin"))
        self.assertEqual(calls[2].args[1], ("cliente_test", "hash_cliente", "cliente"))
        self.assertEqual(calls[1].args[1], ("admin_test",))
        self.assertEqual(calls[3].args[1], ("cliente_test",))
        self.connect.return_value.__exit__.assert_called_once_with(None, None, None)

    def test_role_conflict_aborts_initialization(self):
        self.cursor.fetchone.return_value = ("cliente",)
        with patch("database.generate_password_hash", return_value="hash_ficticio"):
            with self.assertRaisesRegex(ValueError, "rol distinto"):
                database.initialize_users(SETTINGS, ACCOUNTS)
        self.assertIs(self.connect.return_value.__exit__.call_args.args[0], ValueError)

    def test_find_user_uses_bound_parameter(self):
        username = "usuario' de prueba"
        user = {"role": "cliente", "password_hash": "hash_ficticio"}
        self.cursor.fetchone.return_value = user
        self.assertEqual(database.find_user(SETTINGS, username), user)
        query, params = self.cursor.execute.call_args.args
        self.assertIn("WHERE username = %s", query)
        self.assertEqual(params, (username,))

    def test_health_query_success_and_failure(self):
        self.assertTrue(database.is_available(SETTINGS))
        self.cursor.execute.assert_called_once_with("SELECT 1")
        self.cursor.execute.side_effect = psycopg.OperationalError
        self.assertFalse(database.is_available(SETTINGS))


class ConnectionTests(unittest.TestCase):
    def test_connection_timeout(self):
        with patch("database.psycopg.connect") as connect:
            self.assertIs(database.connect(SETTINGS), connect.return_value)
        connect.assert_called_once_with(**SETTINGS, connect_timeout=5)
