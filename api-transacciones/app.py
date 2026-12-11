import time
from datetime import datetime, timezone
from math import isfinite
from uuid import uuid4

from flask import Flask, g, jsonify, request

from auth import AUDIENCE, load_settings, require_roles


def create_app():
    app = Flask(__name__)
    secret, user_roles = load_settings()

    @app.post("/api/pagos")
    @require_roles(secret, user_roles, "admin", "cliente")
    def pagos():
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify(error="Se requiere un objeto JSON con monto y moneda."), 400

        monto = data.get("monto")
        if (
            type(monto) not in (int, float)
            or monto <= 0
            or (isinstance(monto, float) and not isfinite(monto))
        ):
            return jsonify(error="El monto debe ser un número finito mayor que cero."), 400

        moneda = data.get("moneda")
        if moneda != "USD":
            return jsonify(error="La única moneda admitida es USD."), 400

        return jsonify(
            mensaje="Pago simulado exitoso.",
            id_transaccion=str(uuid4()),
            monto=monto,
            moneda=moneda,
            usuario=g.authenticated_user,
            fecha=datetime.now(timezone.utc).isoformat(),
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
        return jsonify(status="UP", service=AUDIENCE)

    return app
