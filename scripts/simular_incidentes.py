"""Demostración interactiva del laboratorio Fintech."""

import getpass
import json
import math
import re
import time
import warnings
from datetime import datetime
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from uuid import UUID

IDENTIDAD = "http://127.0.0.1:5000"
TRANSACCIONES = "http://127.0.0.1:5001"
PROMETHEUS = "http://127.0.0.1:9090"
SERVICIO = "api-transacciones"
TARGETS = ("servicio-identidad", SERVICIO)
PAGO = {"monto": 50.00, "moneda": "USD"}
CONSULTA_UP = 'up{job=~"servicio-identidad|api-transacciones"}'
CONSULTA_SEGURIDAD = 'sum by (service) (increase(http_requests_total{status=~"401|403"}[1m]))'
CONSULTA_OPERATIVA = (
    'sum by (service) (increase(http_requests_total{service="api-transacciones",status="500"}[1m]))'
)
TIMEOUT_HTTP = 5
VENTANA_RAFAGA = 60
INTERVALO_CONSULTA = 5
LIMITE_DETECCION = 45
LIMITE_RECUPERACION = 120
ERROR_SIMULADO = "Fallo simulado de conexión con la pasarela de pagos."
PASOS = {"1": "Flujo normal", "2": "Seguridad", "3": "Operativo", "4": "Latencia"}
MENU = """
====================================
 FINTECH - SIMULADOR DE INCIDENTES
====================================

1. Flujo normal (HTTP 200)
2. Incidente de seguridad (HTTP 401/403)
3. Incidente operativo (HTTP 500)
4. Simular latencia elevada
5. Ejecutar demostración completa
0. Salir
"""


class FalloSimulacion(RuntimeError):
    """Comprobación incompleta que se puede informar sin datos sensibles."""


class SinRedirecciones(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


# Las solicitudes locales no deben salir por un proxy definido en el entorno.
HTTP_LOCAL = build_opener(ProxyHandler({}), SinRedirecciones())


def informar(mensaje):
    print(f"[{datetime.now().astimezone().isoformat(timespec='seconds')}] {mensaje}", flush=True)


def peticion(metodo, url, *, datos=None, token=None, plazo=None, conteos=None):
    destino = urlsplit(url)
    if f"{destino.scheme}://{destino.netloc}" not in (IDENTIDAD, TRANSACCIONES, PROMETHEUS):
        raise FalloSimulacion("La petición está fuera del laboratorio local.")
    cabeceras = {"Accept": "application/json"}
    cuerpo = None
    if datos is not None:
        cabeceras["Content-Type"] = "application/json"
        cuerpo = json.dumps(datos).encode("utf-8")
    if token is not None:
        cabeceras["Authorization"] = f"Bearer {token}"
    solicitud = Request(url, data=cuerpo, headers=cabeceras, method=metodo)
    timeout = TIMEOUT_HTTP
    if plazo is not None:
        timeout = min(timeout, plazo - time.monotonic())
        if timeout <= 0:
            raise FalloSimulacion("Se agotó el tiempo de la comprobación antes de enviar la petición.")

    inicio = time.perf_counter()
    try:
        try:
            respuesta = HTTP_LOCAL.open(solicitud, timeout=timeout)
        except HTTPError as error:
            respuesta = error
        with respuesta:
            codigo = respuesta.getcode()
            if conteos is not None and codigo in conteos:
                conteos[codigo] += 1
            contenido = respuesta.read()
    except TimeoutError:
        raise FalloSimulacion(f"{metodo} {destino.path}: tiempo de espera agotado.") from None
    except (URLError, OSError, HTTPException) as error:
        if isinstance(getattr(error, "reason", None), TimeoutError):
            raise FalloSimulacion(f"{metodo} {destino.path}: tiempo de espera agotado.") from None
        raise FalloSimulacion(f"{metodo} {destino.path}: fallo de conexión.") from None
    duracion = time.perf_counter() - inicio
    try:
        return codigo, json.loads(contenido), duracion
    except (ValueError, RecursionError):
        # Conservar el código incluso si el servidor respondió con un cuerpo no JSON.
        return codigo, None, duracion


def comprobar_salud(conteos):
    for url, nombre in zip((IDENTIDAD, TRANSACCIONES), TARGETS):
        codigo, datos, _ = peticion("GET", url + "/health", conteos=conteos)
        if codigo != 200 or not isinstance(datos, dict) or datos.get("status") != "UP":
            raise FalloSimulacion(f"{nombre} no está UP en /health (HTTP {codigo}).")
        informar(f"{nombre}: /health HTTP 200 UP.")


def consultar_prometheus(consulta, etiqueta, esperadas, plazo=None):
    ruta = "/api/v1/query?" + urlencode({"query": consulta})
    codigo, respuesta, _ = peticion("GET", PROMETHEUS + ruta, plazo=plazo)
    if codigo != 200 or type(respuesta) is not dict or respuesta.get("status") != "success":
        raise FalloSimulacion(f"Prometheus no devolvió una consulta exitosa (HTTP {codigo}).")
    datos = respuesta.get("data")
    if not isinstance(datos, dict) or datos.get("resultType") != "vector":
        raise FalloSimulacion("Prometheus no devolvió un vector instantáneo.")
    series = datos.get("result")
    if not isinstance(series, list):
        raise FalloSimulacion("Prometheus devolvió un vector inválido.")

    valores = {}
    for serie in series:
        if not isinstance(serie, dict) or not isinstance(serie.get("metric"), dict):
            raise FalloSimulacion("Prometheus devolvió una serie inválida.")
        nombre = serie["metric"].get(etiqueta)
        if nombre not in esperadas:
            continue
        if nombre in valores:
            raise FalloSimulacion(f"Prometheus devolvió más de una serie para {nombre}.")
        muestra = serie.get("value")
        try:
            if not isinstance(muestra, list) or len(muestra) != 2:
                raise ValueError
            if type(muestra[1]) not in (str, int, float):
                raise ValueError
            valor = float(muestra[1])
            if not math.isfinite(valor):
                raise ValueError
        except (ValueError, OverflowError):
            raise FalloSimulacion(f"Prometheus no devolvió un valor numérico finito para {nombre}.") from None
        valores[nombre] = valor

    for nombre in esperadas:
        if nombre not in valores:
            raise FalloSimulacion(f"Prometheus no tiene la serie esperada para {nombre}.")
    return valores


def comprobar_targets(plazo=None):
    estados = consultar_prometheus(CONSULTA_UP, "job", TARGETS, plazo)
    for servicio, estado in estados.items():
        if estado != 1:
            raise FalloSimulacion(f"El target {servicio} no está UP.")
    edades = consultar_prometheus(f"time() - timestamp({CONSULTA_UP})", "job", TARGETS, plazo)
    for servicio, edad in edades.items():
        if not 0 <= edad <= 15:
            raise FalloSimulacion(f"La última recolección de {servicio} no es reciente.")


def valor_incidente(consulta, plazo=None):
    valor = consultar_prometheus(consulta, "service", (SERVICIO,), plazo)[SERVICIO]
    comprobar_targets(plazo)
    return valor


def esperar_metrica(consulta, condicion, objetivo, limite, seguimiento=None, *, desde=None):
    plazo = (time.monotonic() if desde is None else desde) + limite
    while time.monotonic() < plazo:
        try:
            valor = valor_incidente(consulta, plazo)
        except FalloSimulacion as error:
            informar(f"Comprobación pendiente: {error}")
        else:
            if seguimiento is not None:
                maximo = seguimiento["maximo"]
                seguimiento["maximo"] = valor if maximo is None else max(maximo, valor)
            informar(f"{SERVICIO}: valor observado {valor}; objetivo {objetivo}.")
            if time.monotonic() < plazo and condicion(valor):
                return True
        restante = plazo - time.monotonic()
        if restante > 0:
            time.sleep(min(INTERVALO_CONSULTA, restante))
    informar(f"Comprobación incompleta para {SERVICIO}: no se observó {objetivo} en {limite} s.")
    return False


def preparar_incidente(consulta):
    valor = valor_incidente(consulta)
    if valor != 0:
        informar(f"{SERVICIO}: valor previo {valor}; esperando una línea de base en cero.")
        if not esperar_metrica(consulta, lambda valor: valor == 0, "línea de base = 0", LIMITE_RECUPERACION):
            raise FalloSimulacion("La métrica previa no volvió a cero; no se envió la ráfaga.")
    muestras = consultar_prometheus(f"sum_over_time({CONSULTA_UP}[1m])", "job", TARGETS)
    for servicio, cantidad in muestras.items():
        if cantidad < 10:
            raise FalloSimulacion(
                f"{servicio} solo tiene {cantidad:g} scrapes exitosos en 1 min; se necesitan al menos 10."
            )
    informar(f"{SERVICIO}: línea de base en cero y recolección comprobada.")


def pedir_credenciales(rol):
    usuario = input(f"Usuario con rol {rol} [{rol}]: ").strip() or rol
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            contrasena = getpass.getpass(f"Contraseña de {rol}: ")
    except getpass.GetPassWarning:
        raise FalloSimulacion("Usa una terminal interactiva para ingresar la contraseña sin eco.") from None
    if not contrasena:
        raise FalloSimulacion("La contraseña no puede estar vacía.")
    return usuario, contrasena


def iniciar_sesion(cuenta, rol, conteos):
    usuario, contrasena = cuenta
    inicio = time.monotonic()
    codigo, datos, _ = peticion(
        "POST", IDENTIDAD + "/auth/login", datos={"username": usuario, "password": contrasena},
        conteos=conteos,
    )
    if codigo != 200 or not isinstance(datos, dict):
        raise FalloSimulacion(f"No se confirmó el login con rol {rol} (HTTP {codigo}).")
    token = datos.get("access_token")
    caducidad = datos.get("expires_in")
    if (
        not isinstance(token, str) or re.fullmatch(r"[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+){2}", token) is None
        or datos.get("token_type") != "Bearer" or type(caducidad) is not int or caducidad <= 0
    ):
        raise FalloSimulacion("El login no devolvió un Bearer válido con expiración positiva.")
    vence = inicio + caducidad
    codigo, datos, _ = peticion(
        "GET", IDENTIDAD + "/auth/verify", token=token, plazo=vence - 1, conteos=conteos,
    )
    if (
        codigo != 200 or not isinstance(datos, dict) or datos.get("valid") is not True
        or datos.get("role") != rol or datos.get("username") != usuario
    ):
        raise FalloSimulacion(f"No se verificó el JWT con el rol {rol} (HTTP {codigo}).")
    informar(f"Autenticación y verificación HTTP 200. Rol: {rol}. Vigencia anunciada: {caducidad} s.")
    return token, vence


def renovar_si_necesario(sesion, cuenta, rol, conteos):
    if time.monotonic() + TIMEOUT_HTTP + 1 < sesion[1]:
        return sesion
    informar(f"Renovando la sesión {rol} mediante Identidad.")
    return iniciar_sesion(cuenta, rol, conteos)


def pagar(sesion, usuario, conteos):
    token, vence = sesion
    try:
        codigo, datos, _ = peticion(
            "POST", TRANSACCIONES + "/api/pagos", datos=PAGO, token=token,
            plazo=vence - 1, conteos=conteos,
        )
    except FalloSimulacion as error:
        raise FalloSimulacion(
            f"{error} El pago pudo haberse registrado; no se reintenta automáticamente."
        ) from None
    if codigo != 200:
        raise FalloSimulacion(f"El pago no devolvió HTTP 200 (recibido: {codigo}).")
    if (
        not isinstance(datos, dict) or not isinstance(datos.get("mensaje"), str)
        or type(datos.get("monto")) not in (int, float) or datos["monto"] != PAGO["monto"]
        or datos.get("moneda") != PAGO["moneda"] or datos.get("usuario") != usuario
    ):
        raise FalloSimulacion("El HTTP 200 del pago no contiene los campos esperados.")
    try:
        identificador = UUID(datos["id_transaccion"])
        fecha = datetime.fromisoformat(datos["fecha"])
        if fecha.tzinfo is None:
            raise ValueError
    except (KeyError, TypeError, ValueError, AttributeError):
        raise FalloSimulacion("El HTTP 200 del pago no contiene un UUID y una fecha válidos.") from None
    informar(
        f"Pago HTTP 200: UUID {identificador}, monto {datos['monto']:.2f} {datos['moneda']}, "
        f"fecha {fecha.isoformat()}. Registrado en PostgreSQL según el contrato de la API."
    )


def alterar_firma(token):
    partes = token.split(".")
    if len(partes) != 3 or not all(partes):
        raise FalloSimulacion("El JWT no tiene tres segmentos válidos.")
    firma = partes[2]
    partes[2] = ("B" if firma[0] == "A" else "A") + firma[1:]
    return ".".join(partes)


def rafaga(metodo, ruta, cantidad, esperado, token, vence, conteos, datos=None):
    inicio = time.monotonic()
    plazo = min(inicio + VENTANA_RAFAGA, vence - 1)
    for numero in range(1, cantidad + 1):
        codigo, respuesta, _ = peticion(
            metodo, TRANSACCIONES + ruta, datos=datos, token=token, plazo=plazo, conteos=conteos,
        )
        coincide = codigo == esperado
        if esperado == 500:
            coincide = coincide and respuesta == {"error": ERROR_SIMULADO}
        estado = "error esperado" if coincide else "resultado inesperado"
        informar(f"{numero}/{cantidad} {metodo} {ruta}: HTTP {codigo} ({estado}; se esperaba {esperado}).")
        if not coincide:
            raise FalloSimulacion("Se interrumpió la ráfaga por una respuesta inesperada.")
        fin = time.monotonic()
        if fin >= plazo:
            raise FalloSimulacion("La ráfaga excedió la ventana de 1 minuto o la vigencia del JWT.")
    informar(f"Ráfaga completada en {fin - inicio:.2f} s.")
    return fin


def verificar_403(sesion, conteos):
    token, vence = sesion
    codigo, datos, _ = peticion(
        "GET", TRANSACCIONES + "/api/error", token=token, plazo=vence - 1, conteos=conteos,
    )
    esperado = codigo == 403 and datos == {"error": "Permisos insuficientes."}
    resultado = "permisos insuficientes (esperado)" if esperado else "respuesta inesperada"
    informar(f"Comprobación adicional, fuera de las 15 peticiones: GET /api/error, HTTP {codigo}: {resultado}.")
    if not esperado:
        raise FalloSimulacion("No se confirmó el HTTP 403 independiente.")


def simular_incidente(tipo, cuenta, conteos, seguimiento):
    seguridad = tipo == "Seguridad"
    consulta, umbral, rol = (
        (CONSULTA_SEGURIDAD, 10, "cliente") if seguridad else (CONSULTA_OPERATIVA, 5, "admin")
    )
    preparar_incidente(consulta)
    sesion = iniciar_sesion(cuenta, rol, conteos)
    token, vence = sesion
    if seguridad:
        fin_rafaga = rafaga("POST", "/api/pagos", 15, 401, alterar_firma(token), vence, conteos, PAGO)
        sesion = renovar_si_necesario(sesion, cuenta, rol, conteos)
        verificar_403(sesion, conteos)
    else:
        fin_rafaga = rafaga("GET", "/api/error", 8, 500, token, vence, conteos)

    detectado = esperar_metrica(
        consulta, lambda valor: valor > umbral, f"umbral > {umbral}", LIMITE_DETECCION, seguimiento,
        desde=fin_rafaga,
    )
    if detectado:
        informar(f"Umbral > {umbral} superado para {SERVICIO}.")
    try:
        sesion = renovar_si_necesario(sesion, cuenta, rol, conteos)
        pagar(sesion, cuenta[0], conteos)
    except FalloSimulacion as error:
        fallo_pago = error
        informar(f"Pago posterior no confirmado: {error}")
    else:
        fallo_pago = None
    seguimiento["recuperada"] = esperar_metrica(
        consulta, lambda valor: valor == 0, "recuperación = 0", LIMITE_RECUPERACION, seguimiento,
    )
    if seguimiento["recuperada"]:
        informar(f"Métrica recuperada para {SERVICIO}: valor real de cero, con los targets UP.")
    pendientes = []
    if not detectado:
        pendientes.append(f"umbral > {umbral} no confirmado")
    if fallo_pago:
        pendientes.append("pago posterior no confirmado")
    if not seguimiento["recuperada"]:
        pendientes.append("recuperación no confirmada")
    if pendientes:
        raise FalloSimulacion("; ".join(pendientes) + ". No se repitió el incidente.")


def simular_latencia(cuenta, conteos):
    sesion = iniciar_sesion(cuenta, "cliente", conteos)
    tiempos = []
    for numero in range(1, 7):
        token, vence = renovar_si_necesario(sesion, cuenta, "cliente", conteos)
        sesion = token, vence
        codigo, _, duracion = peticion(
            "GET", TRANSACCIONES + "/api/lento", token=token, plazo=vence - 1, conteos=conteos,
        )
        estado = "esperado" if codigo == 200 else "inesperado"
        informar(f"{numero}/6 GET /api/lento: HTTP {codigo} ({estado}), {duracion:.2f} s.")
        if codigo != 200:
            raise FalloSimulacion("No se completó la simulación de latencia con HTTP 200.")
        tiempos.append(duracion)
        if numero < 6:
            time.sleep(10 if numero == 1 else 2)
    promedio = sum(tiempos) / len(tiempos)
    informar(f"Promedio medido por el cliente: {promedio:.2f} s; distinto del p95 de Prometheus.")
    return promedio


def mostrar_resumen(estados, conteos, incidentes, promedio, inicio):
    informar("Resumen")
    for nombre, estado in estados.items():
        print(f"  {nombre}: {estado}")
    print("  Respuestas observadas: " + ", ".join(f"HTTP {c}: {n}" for c, n in conteos.items()))
    for nombre, resultado in incidentes.items():
        maximo = resultado["maximo"]
        recuperada = resultado["recuperada"]
        valor = str(maximo) if maximo is not None else "sin observar"
        estado = "confirmada" if recuperada else "no confirmada" if recuperada is False else "pendiente"
        print(f"  {nombre}: máximo {valor}; recuperación {estado}.")
    if promedio is not None:
        print(f"  Latencia media del cliente: {promedio:.2f} s.")
    print(f"  Duración total: {time.monotonic() - inicio:.2f} s.")
    print("  Verifica manualmente FIRING y RESOLVED en Telegram; el simulador solo comprueba métricas.")


def ejecutar_escenarios(opcion):
    inicio = time.monotonic()
    estados = dict.fromkeys(PASOS.values(), "no ejecutado")
    conteos = dict.fromkeys((401, 403, 500), 0)
    incidentes = {tipo: {"maximo": None, "recuperada": None} for tipo in ("Seguridad", "Operativo")}
    promedio = None
    paso = "Comprobación inicial"
    try:
        comprobar_salud(conteos)
        cuentas = {}
        if opcion != "3":
            cuentas["cliente"] = pedir_credenciales("cliente")
        if opcion in ("3", "5"):
            cuentas["admin"] = pedir_credenciales("admin")
        pasos = PASOS if opcion == "5" else (opcion,)
        for indice, clave in enumerate(pasos):
            paso = PASOS[clave]
            informar(f"Iniciando: {paso}.")
            if indice:
                comprobar_salud(conteos)
            if clave == "1":
                sesion = iniciar_sesion(cuentas["cliente"], "cliente", conteos)
                pagar(sesion, cuentas["cliente"][0], conteos)
            elif clave in ("2", "3"):
                cuenta = cuentas["cliente" if clave == "2" else "admin"]
                simular_incidente(paso, cuenta, conteos, incidentes[paso])
            else:
                promedio = simular_latencia(cuentas["cliente"], conteos)
            estados[paso] = "completado"
    except (FalloSimulacion, KeyboardInterrupt, EOFError) as error:
        if paso in estados:
            estados[paso] = "incompleto"
        motivo = str(error) if isinstance(error, FalloSimulacion) else "interrumpido por el usuario."
        informar(f"{paso}: {motivo}")
    finally:
        mostrar_resumen(estados, conteos, incidentes, promedio, inicio)


def main():
    try:
        while True:
            print(MENU)
            opcion = input("Selecciona una opción: ").strip()
            if opcion == "0":
                break
            if opcion in PASOS or opcion == "5":
                ejecutar_escenarios(opcion)
            else:
                informar("Opción inválida. Elige un número del 0 al 5.")
    except (KeyboardInterrupt, EOFError):
        print()
    informar("Fin del simulador.")


if __name__ == "__main__":
    main()
