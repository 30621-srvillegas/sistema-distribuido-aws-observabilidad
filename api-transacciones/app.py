import json
import time
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from uuid import uuid4

import psycopg
from flask import Flask, g, jsonify, request

import database
from auth import AUDIENCE, load_settings, require_roles
from metricas import configurar_metricas

MAX_AMOUNT = Decimal("9999999999.99")
CENT = Decimal("0.01")


def create_app():
    app = Flask(__name__)
    secret, user_roles = load_settings()
    db_settings = database.load_settings()
    configurar_metricas(app, AUDIENCE, {
        ("POST", "/api/pagos"): ("200", "400", "401", "403", "500"),
        ("GET", "/api/error"): ("401", "403", "500"),
        ("GET", "/api/lento"): ("200", "401", "403", "500"),
    })

    @app.post("/api/pagos")
    @require_roles(secret, user_roles, "admin", "cliente")
    def pagos():
        try:
            # Leer los decimales del JSON sin redondearlos a un float.
            data = json.loads(request.get_data(), parse_float=Decimal) if request.is_json else None
        except (ValueError, InvalidOperation, RecursionError):
            data = None
        if not isinstance(data, dict):
            return jsonify(error="Se requiere un objeto JSON con monto y moneda."), 400

        monto = data.get("monto")
        if type(monto) is int:
            monto = Decimal(monto)
        if not isinstance(monto, Decimal) or not monto.is_finite() or monto <= 0:
            return jsonify(error="El monto debe ser un número finito mayor que cero."), 400
        if monto > MAX_AMOUNT:
            return jsonify(error="El monto no puede superar 9999999999.99."), 400
        monto_centavos = monto.quantize(CENT)
        if monto != monto_centavos:
            return jsonify(error="El monto debe tener como máximo dos decimales significativos."), 400

        moneda = data.get("moneda")
        if moneda != "USD":
            return jsonify(error="La única moneda admitida es USD."), 400

        transaction_id = uuid4()
        username = g.authenticated_user
        date = datetime.now(timezone.utc)
        try:
            database.insert_transaction(
                db_settings, transaction_id, username, monto_centavos, moneda, date
            )
        except psycopg.Error:
            return jsonify(error="No se pudo registrar la transacción."), 500

        return jsonify(
            mensaje="Pago simulado exitoso.",
            id_transaccion=str(transaction_id),
            monto=float(monto_centavos),
            moneda=moneda,
            usuario=username,
            fecha=date.isoformat(),
        )

    @app.get("/api/error")
    @require_roles(secret, user_roles, "admin")
    def error_simulado():
        return jsonify(error="Fallo simulado de conexión con la pasarela de pagos."), 500

    @app.get("/api/lento")
    @require_roles(secret, user_roles, "admin", "cliente")
    def respuesta_lenta():
        time.sleep(3)
        return jsonify(mensaje="Respuesta lenta simulada.")

    @app.get("/health")
    def health():
        if not database.is_available(db_settings):
            return jsonify(status="DOWN", service=AUDIENCE), 503
        return jsonify(status="UP", service=AUDIENCE)

    return app
