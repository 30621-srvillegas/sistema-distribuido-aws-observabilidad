import re
from secrets import token_hex

import psycopg
from flask import Flask, jsonify, request
from werkzeug.security import generate_password_hash

import database
from auth import ISSUER, authenticate, issue_token, load_settings, valid_username, verify_token
from metricas import configurar_metricas

BEARER_HEADER = re.compile(
    r"Bearer +([A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+)",
    re.IGNORECASE | re.ASCII,
)


def create_app():
    app = Flask(__name__)
    secret, expires_in, accounts = load_settings()
    db_settings = database.load_settings()
    try:
        database.initialize_users(db_settings, accounts)
    except psycopg.Error:
        raise RuntimeError("No se pudieron inicializar los usuarios en PostgreSQL.") from None
    dummy_hash = generate_password_hash(token_hex(32))
    configurar_metricas(app, ISSUER, {
        ("POST", "/auth/login"): ("200", "400", "401", "500"),
        ("GET", "/auth/verify"): ("200", "401", "500"),
    })

    @app.errorhandler(psycopg.Error)
    def database_error(_error):
        return jsonify(error="No se pudo acceder a los datos de identidad."), 500

    @app.post("/auth/login")
    def login():
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify(error="Se requiere un objeto JSON con username y password."), 400

        username = data.get("username")
        password = data.get("password")
        if not valid_username(username) or not isinstance(password, str) or not password.strip():
            return jsonify(error="Los campos username y password deben ser cadenas válidas."), 400
        try:
            password.encode("utf-8")
        except UnicodeEncodeError:
            return jsonify(error="Los campos username y password deben ser cadenas válidas."), 400

        role = authenticate(db_settings, dummy_hash, username, password)
        if role is None:
            return jsonify(error="Credenciales inválidas."), 401

        return jsonify(
            access_token=issue_token(secret, expires_in, username, role),
            token_type="Bearer",
            expires_in=expires_in,
        ), 200, {"Cache-Control": "no-store"}

    @app.get("/auth/verify")
    def verify():
        authorization = request.headers.get("Authorization", "")
        match = BEARER_HEADER.fullmatch(authorization)
        claims = verify_token(secret, db_settings, match[1]) if match else None
        if claims is None:
            return jsonify(valid=False, error="Token inválido o ausente."), 401, {
                "WWW-Authenticate": "Bearer",
            }

        return jsonify(valid=True, username=claims["sub"], role=claims["role"], exp=claims["exp"])

    @app.get("/health")
    def health():
        if not database.is_available(db_settings):
            return jsonify(status="DOWN", service=ISSUER), 503
        return jsonify(status="UP", service=ISSUER)

    return app
