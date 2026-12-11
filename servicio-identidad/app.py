import re

from flask import Flask, jsonify, request

from auth import ISSUER, authenticate, issue_token, load_settings, valid_username, verify_token

BEARER_HEADER = re.compile(
    r"Bearer +([A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+)",
    re.IGNORECASE | re.ASCII,
)


def create_app():
    app = Flask(__name__)
    secret, expires_in, users = load_settings()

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

        role = authenticate(users, username, password)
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
        claims = verify_token(secret, users, match[1]) if match else None
        if claims is None:
            return jsonify(valid=False, error="Token inválido o ausente."), 401, {
                "WWW-Authenticate": "Bearer",
            }

        return jsonify(valid=True, username=claims["sub"], role=claims["role"], exp=claims["exp"])

    @app.get("/health")
    def health():
        return jsonify(status="UP", service=ISSUER)

    return app
