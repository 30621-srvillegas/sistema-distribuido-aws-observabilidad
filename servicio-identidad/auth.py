import os
from base64 import urlsafe_b64decode, urlsafe_b64encode
from datetime import datetime, timezone

import jwt
from werkzeug.security import check_password_hash

from database import find_user

ALGORITHM = "HS256"
ISSUER = "servicio-identidad"
AUDIENCE = "api-transacciones"
REQUIRED_CLAIMS = ["sub", "role", "iss", "aud", "iat", "exp"]

REQUIRED_SETTINGS = (
    "JWT_SECRET",
    "JWT_ALGORITHM",
    "JWT_EXPIRATION_MINUTES",
    "TEST_ADMIN_USERNAME",
    "TEST_ADMIN_PASSWORD",
    "TEST_CLIENTE_USERNAME",
    "TEST_CLIENTE_PASSWORD",
)
EXAMPLE_SECRETS = {
    "secreto-jwt-de-ejemplo",
    "clave-admin-de-ejemplo",
    "clave-cliente-de-ejemplo",
    "clave-grafana-de-ejemplo",
}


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

    for name in ("JWT_SECRET", "TEST_ADMIN_PASSWORD", "TEST_CLIENTE_PASSWORD"):
        if settings[name].strip() in EXAMPLE_SECRETS:
            raise ValueError(f"{name} no puede contener un valor de ejemplo.")

    secret = settings["JWT_SECRET"]
    if len(secret.encode("utf-8")) < 32:
        raise ValueError("JWT_SECRET debe tener al menos 32 bytes.")
    if settings["JWT_ALGORITHM"] != ALGORITHM:
        raise ValueError("JWT_ALGORITHM debe ser HS256.")

    try:
        minutes = int(settings["JWT_EXPIRATION_MINUTES"])
    except ValueError:
        raise ValueError("JWT_EXPIRATION_MINUTES debe ser un entero positivo.") from None
    if minutes <= 0:
        raise ValueError("JWT_EXPIRATION_MINUTES debe ser un entero positivo.")

    admin = settings["TEST_ADMIN_USERNAME"]
    cliente = settings["TEST_CLIENTE_USERNAME"]
    if not valid_username(admin) or not valid_username(cliente) or admin == cliente:
        raise ValueError(
            "TEST_ADMIN_USERNAME y TEST_CLIENTE_USERNAME deben ser válidos y distintos."
        )

    accounts = (
        (admin, settings["TEST_ADMIN_PASSWORD"], "admin"),
        (cliente, settings["TEST_CLIENTE_PASSWORD"], "cliente"),
    )
    return secret, minutes * 60, accounts


def authenticate(db_settings, dummy_hash, username, password):
    user = find_user(db_settings, username)
    # Verificar un hash incluso si el usuario no existe evita una respuesta inmediata.
    password_hash = user["password_hash"] if user is not None else dummy_hash
    if check_password_hash(password_hash, password) and user is not None:
        return user["role"]
    return None


def issue_token(secret, expires_in, username, role):
    issued_at = int(datetime.now(timezone.utc).timestamp())
    claims = {
        "sub": username,
        "role": role,
        "iss": ISSUER,
        "aud": AUDIENCE,
        "iat": issued_at,
        "exp": issued_at + expires_in,
    }
    return jwt.encode(claims, secret, algorithm=ALGORITHM)


def verify_token(secret, db_settings, token):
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
    if not valid_username(username) or claims["role"] not in ("admin", "cliente"):
        return None
    if type(claims["iat"]) is not int or type(claims["exp"]) is not int:
        return None
    if claims["exp"] <= claims["iat"]:
        return None

    user = find_user(db_settings, username)
    if user is None or user["role"] != claims["role"]:
        return None
    return claims
