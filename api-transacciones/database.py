import os

import psycopg


def load_settings():
    variables = {
        "host": "DB_HOST",
        "port": "DB_PORT",
        "dbname": "DB_NAME",
        "user": "DB_USER",
        "password": "DB_PASSWORD",
    }
    settings = {key: os.environ.get(name, "") for key, name in variables.items()}
    missing = [variables[key] for key, value in settings.items() if not value.strip()]
    if missing:
        raise ValueError(f"Faltan variables de PostgreSQL: {', '.join(missing)}.")

    try:
        settings["port"] = int(settings["port"])
    except ValueError:
        raise ValueError("DB_PORT debe ser un entero entre 1 y 65535.") from None
    if not 1 <= settings["port"] <= 65535:
        raise ValueError("DB_PORT debe ser un entero entre 1 y 65535.")
    return settings


def connect(settings):
    return psycopg.connect(**settings, connect_timeout=5)


def insert_transaction(settings, transaction_id, username, amount, currency, date):
    with connect(settings) as connection, connection.cursor() as cursor:
        cursor.execute(
            """
            INSERT INTO public.transacciones (id, usuario, monto, moneda, fecha)
            VALUES (%s, %s, %s, %s, %s)
            """,
            (transaction_id, username, amount, currency, date),
        )


def is_available(settings):
    try:
        with connect(settings) as connection, connection.cursor() as cursor:
            cursor.execute("SELECT 1")
    except psycopg.Error:
        return False
    return True
