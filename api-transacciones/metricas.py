from time import perf_counter

from flask import Response, g, request
from prometheus_client import CONTENT_TYPE_LATEST, CollectorRegistry, Counter, Histogram, generate_latest

ETIQUETAS = ("service", "method", "endpoint", "status")
BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2, 3, 4, 5, 10)


def configurar_metricas(app, nombre_servicio, rutas):
    registro = CollectorRegistry()
    peticiones = Counter(
        "http_requests_total", "Peticiones HTTP completadas.", ETIQUETAS, registry=registro
    )
    duracion = Histogram(
        "http_request_duration_seconds",
        "Duración de las peticiones HTTP en segundos.",
        ETIQUETAS,
        buckets=BUCKETS,
        registry=registro,
    )

    for (metodo, ruta), estados in rutas.items():
        for estado in estados:
            peticiones.labels(nombre_servicio, metodo, ruta, estado)

    @app.before_request
    def iniciar_medicion():
        regla = request.url_rule
        if regla is not None and (request.method, regla.rule) in rutas:
            g.inicio_metrica_http = perf_counter()

    @app.after_request
    def registrar_peticion(respuesta):
        inicio = g.pop("inicio_metrica_http", None)
        regla = request.url_rule
        if inicio is not None and regla is not None:
            etiquetas = (nombre_servicio, request.method, regla.rule, str(respuesta.status_code))
            segundos = perf_counter() - inicio
            peticiones.labels(*etiquetas).inc()
            duracion.labels(*etiquetas).observe(segundos)
        return respuesta

    @app.get("/metrics")
    def exponer_metricas():
        return Response(generate_latest(registro), content_type=CONTENT_TYPE_LATEST)
