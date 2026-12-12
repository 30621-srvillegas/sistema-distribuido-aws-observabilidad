import os
import re
from base64 import urlsafe_b64decode, urlsafe_b64encode
from functools import wraps

import jwt
from flask import g, jsonify, request

ALGORITHM = "HS256"
ISSUER = "servicio-identidad"
AUDIENCE = "api-transacciones"
REQUIRED_CLAIMS = ["sub", "role", "iss", "aud", "iat", "exp"]
REQUIRED_SETTINGS = (
    "JWT_SECRET",
    "JWT_ALGORITHM",
    "TEST_ADMIN_USERNAME",
    "TEST_CLIENTE_USERNAME",
)
EXAMPLE_SECRETS = {
    "secreto-jwt-de-ejemplo",
    "clave-admin-de-ejemplo",
    "clave-cliente-de-ejemplo",
    "clave-grafana-de-ejemplo",
}
BEARER_HEADER = re.compile(
    r"Bearer +([A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+)",
    re.IGNORECASE | re.ASCII,
)


def valid_username(value):
    return (
        isinstance(value, str)
        and 1 <= len(value) <= 100
        and value.isprintable()
        and value == value.strip()
    )


def load_settings():
    settings = {name: os.environ.get(name, "") for name in REQUIRED_SETTINGS}
    missing = [name for name, value in settings.items() if not value.strip()]
    if missing:
        raise ValueError(f"Faltan variables de entorno: {', '.join(missing)}.")

    secret = settings["JWT_SECRET"]
    if secret.strip() in EXAMPLE_SECRETS:
        raise ValueError("JWT_SECRET no puede contener un valor de ejemplo.")
    if len(secret.encode("utf-8")) < 32:
        raise ValueError("JWT_SECRET debe tener al menos 32 bytes.")
    if settings["JWT_ALGORITHM"] != ALGORITHM:
        raise ValueError("JWT_ALGORITHM debe ser HS256.")

    admin = settings["TEST_ADMIN_USERNAME"]
    cliente = settings["TEST_CLIENTE_USERNAME"]
    if not valid_username(admin) or not valid_username(cliente) or admin == cliente:
        raise ValueError(
            "TEST_ADMIN_USERNAME y TEST_CLIENTE_USERNAME deben ser válidos y distintos."
        )

    return secret, {admin: "admin", cliente: "cliente"}


def verify_token(secret, user_roles, token):
    try:
        signature = token.rsplit(".", 1)[-1]
        decoded_signature = urlsafe_b64decode(signature + "=")
        # La firma debe tener una única representación base64url sin relleno.
        if urlsafe_b64encode(decoded_signature).rstrip(b"=").decode("ascii") != signature:
            return None

        claims = jwt.decode(
            token,
            secret,
            algorithms=[ALGORITHM],
            issuer=ISSUER,
            audience=AUDIENCE,
            options={"require": REQUIRED_CLAIMS, "strict_aud": True},
        )
    except (jwt.InvalidTokenError, TypeError, ValueError, OverflowError):
        return None

    username = claims["sub"]
    if not valid_username(username) or username not in user_roles:
        return None
    if claims["role"] != user_roles[username]:
        return None
    if type(claims["iat"]) is not int or type(claims["exp"]) is not int:
        return None
    if claims["exp"] <= claims["iat"]:
        return None
    return claims


def require_roles(secret, user_roles, *allowed_roles):
    def decorator(view):
        @wraps(view)
        def protected_view(*args, **kwargs):
            authorization = request.headers.get("Authorization", "")
            match = BEARER_HEADER.fullmatch(authorization)
            claims = verify_token(secret, user_roles, match[1]) if match else None
            if claims is None:
                return jsonify(error="Token inválido o ausente."), 401, {
                    "WWW-Authenticate": "Bearer",
                }
            if claims["role"] not in allowed_roles:
                return jsonify(error="Permisos insuficientes."), 403

            g.authenticated_user = claims["sub"]
            return view(*args, **kwargs)

        return protected_view

    return decorator
