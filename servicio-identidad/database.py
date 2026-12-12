import os

import psycopg
from psycopg.rows import dict_row
from werkzeug.security import generate_password_hash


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


def initialize_users(settings, accounts):
    with connect(settings) as connection, connection.cursor() as cursor:
        for username, password, role in accounts:
            cursor.execute(
                """
                INSERT INTO public.usuarios (username, password_hash, role)
                VALUES (%s, %s, %s)
                ON CONFLICT (username) DO NOTHING
                """,
                (username, generate_password_hash(password), role),
            )
            cursor.execute("SELECT role FROM public.usuarios WHERE username = %s", (username,))
            if cursor.fetchone() != (role,):
                raise ValueError("Una cuenta persistente tiene un rol distinto al configurado.")


def find_user(settings, username):
    with connect(settings) as connection, connection.cursor(row_factory=dict_row) as cursor:
        cursor.execute(
            "SELECT role, password_hash FROM public.usuarios WHERE username = %s",
            (username,),
        )
        return cursor.fetchone()


def is_available(settings):
    try:
        with connect(settings) as connection, connection.cursor() as cursor:
            cursor.execute("SELECT 1")
    except psycopg.Error:
        return False
    return True
