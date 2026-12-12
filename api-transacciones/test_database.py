import unittest
from datetime import datetime, timezone
from decimal import Decimal
from unittest.mock import patch
from uuid import uuid4

import psycopg

import database

SETTINGS = {
    "host": "postgres_test",
    "port": 5432,
    "dbname": "transacciones_test",
    "user": "transacciones_test",
    "password": "fixture-para-pruebas-de-conexion",
}


class DatabaseTests(unittest.TestCase):
    def setUp(self):
        self.connect = self.enterContext(patch("database.connect"))
        self.connection = self.connect.return_value.__enter__.return_value
        self.cursor = self.connection.cursor.return_value.__enter__.return_value
        self.payment = (
            uuid4(), "cliente' de prueba", Decimal("50.25"), "USD", datetime.now(timezone.utc)
        )

    def test_insert_uses_bound_parameters_and_successful_context_exit(self):
        database.insert_transaction(SETTINGS, *self.payment)
        self.connect.assert_called_once_with(SETTINGS)
        query, params = self.cursor.execute.call_args.args
        self.assertIn("INSERT INTO public.transacciones", query)
        self.assertIn("VALUES (%s, %s, %s, %s, %s)", query)
        self.assertEqual(params, self.payment)
        self.connect.return_value.__exit__.assert_called_once_with(None, None, None)

    def test_failed_insert_exits_connection_with_error_for_rollback(self):
        self.cursor.execute.side_effect = psycopg.IntegrityError
        with self.assertRaises(psycopg.IntegrityError):
            database.insert_transaction(SETTINGS, *self.payment)
        self.assertIs(self.connect.return_value.__exit__.call_args.args[0], psycopg.IntegrityError)

    def test_failed_commit_propagates(self):
        self.connect.return_value.__exit__.side_effect = psycopg.OperationalError
        with self.assertRaises(psycopg.OperationalError):
            database.insert_transaction(SETTINGS, *self.payment)

    def test_health_query_success_and_failure(self):
        self.assertTrue(database.is_available(SETTINGS))
        self.cursor.execute.assert_called_once_with("SELECT 1")
        self.connect.side_effect = psycopg.OperationalError
        self.assertFalse(database.is_available(SETTINGS))


class ConnectionTests(unittest.TestCase):
    def test_connection_timeout(self):
        with patch("database.psycopg.connect") as connect:
            self.assertIs(database.connect(SETTINGS), connect.return_value)
        connect.assert_called_once_with(**SETTINGS, connect_timeout=5)
