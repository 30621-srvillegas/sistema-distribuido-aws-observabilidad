import json
import unittest
from io import BytesIO
from unittest.mock import call, patch
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlsplit

import simular_incidentes as sim

TOKEN = "cabecera.cuerpo.Afirma"
CUENTA = ("cliente_prueba", "contrasena-ficticia")


class RespuestaHTTP(BytesIO):
    def __init__(self, codigo, contenido):
        super().__init__(contenido)
        self.codigo = codigo

    def getcode(self):
        return self.codigo


class Reloj:
    def __init__(self):
        self.ahora = 100.0

    def monotonic(self):
        return self.ahora

    def sleep(self, segundos):
        self.ahora += segundos


def instalar_reloj(prueba):
    reloj = Reloj()
    prueba.enterContext(patch.object(sim.time, "monotonic", reloj.monotonic))
    prueba.enterContext(patch.object(sim.time, "sleep", reloj.sleep))
    return reloj


def vector(*series):
    return {
        "status": "success",
        "data": {"resultType": "vector", "result": [
            {"metric": etiquetas, "value": [100, valor]} for etiquetas, valor in series
        ]},
    }


class PeticionesHTTP(unittest.TestCase):
    def setUp(self):
        self.abrir = self.enterContext(patch.object(sim.HTTP_LOCAL, "open"))

    def test_http_200_con_json_bearer_y_duracion(self):
        self.abrir.return_value = RespuestaHTTP(200, b'{"status":"UP"}')
        with patch.object(sim.time, "perf_counter", side_effect=[4, 4.25]):
            resultado = sim.peticion(
                "POST", sim.IDENTIDAD + "/auth/login", datos={"username": "ficticio"}, token=TOKEN,
            )
        self.assertEqual(resultado, (200, {"status": "UP"}, 0.25))
        solicitud = self.abrir.call_args.args[0]
        self.assertEqual(solicitud.get_method(), "POST")
        self.assertEqual(json.loads(solicitud.data), {"username": "ficticio"})
        self.assertEqual(solicitud.get_header("Authorization"), f"Bearer {TOKEN}")
        self.abrir.assert_called_once()

    def test_http_401_403_y_500_son_respuestas_y_se_cuentan(self):
        url = sim.TRANSACCIONES + "/api/error"
        conteos = dict.fromkeys((401, 403, 500), 0)
        for codigo in conteos:
            with self.subTest(codigo=codigo):
                self.abrir.side_effect = HTTPError(url, codigo, "Prueba", {}, BytesIO(b'{"error":"demo"}'))
                status, datos, duracion = sim.peticion("GET", url, conteos=conteos)
                self.assertEqual((status, datos), (codigo, {"error": "demo"}))
                self.assertGreaterEqual(duracion, 0)
        self.assertEqual(conteos, {401: 1, 403: 1, 500: 1})

    def test_fallos_de_red_no_son_http_500_y_no_se_reintenta_pago(self):
        for error, mensaje in (
            (URLError("Prueba"), "fallo de conexión"),
            (TimeoutError(), "tiempo de espera agotado"),
            (URLError(TimeoutError()), "tiempo de espera agotado"),
        ):
            with self.subTest(mensaje=mensaje):
                self.abrir.reset_mock()
                self.abrir.side_effect = error
                conteos = {500: 0}
                with self.assertRaisesRegex(sim.FalloSimulacion, mensaje):
                    sim.peticion("POST", sim.TRANSACCIONES + "/api/pagos", datos=sim.PAGO, conteos=conteos)
                self.abrir.assert_called_once()
                self.assertEqual(conteos[500], 0)

    def test_json_invalido_conserva_el_codigo_http(self):
        self.abrir.return_value = RespuestaHTTP(200, b"<html>Error</html>")
        codigo, contenido, _ = sim.peticion("GET", sim.IDENTIDAD + "/health")
        self.assertEqual(codigo, 200)
        self.assertIsNone(contenido)

    def test_rechaza_destinos_externos_y_no_sigue_redirecciones(self):
        with self.assertRaisesRegex(sim.FalloSimulacion, "fuera del laboratorio"):
            sim.peticion("GET", "https://example.org/")
        self.abrir.assert_not_called()
        redirect = sim.SinRedirecciones()
        self.assertIsNone(redirect.redirect_request(None, None, 302, "", {}, "https://example.org/"))

    def test_plazo_agotado_no_abre_conexion(self):
        reloj = instalar_reloj(self)
        with self.assertRaisesRegex(sim.FalloSimulacion, "antes de enviar"):
            sim.peticion("POST", sim.TRANSACCIONES + "/api/pagos", plazo=reloj.ahora)
        self.abrir.assert_not_called()


class ConsultasPrometheus(unittest.TestCase):
    def setUp(self):
        self.peticion = self.enterContext(patch.object(sim, "peticion"))
        self.enterContext(patch.object(sim, "informar"))

    def test_interpreta_json_codifica_promql_y_selecciona_el_servicio(self):
        datos = vector(({"service": "servicio-identidad"}, "20"), ({"service": sim.SERVICIO}, "0.5"))
        self.peticion.return_value = (200, datos, 0)
        valores = sim.consultar_prometheus(sim.CONSULTA_SEGURIDAD, "service", (sim.SERVICIO,))
        self.assertEqual(valores, {sim.SERVICIO: 0.5})
        metodo, url = self.peticion.call_args.args
        self.assertEqual(metodo, "GET")
        self.assertEqual(url, sim.PROMETHEUS + "/api/v1/query?" + urlencode({"query": sim.CONSULTA_SEGURIDAD}))
        self.assertEqual(parse_qs(urlsplit(url).query)["query"], [sim.CONSULTA_SEGURIDAD])

    def test_no_confunde_serie_ausente_o_valor_no_finito_con_cero(self):
        respuestas = [
            (200, vector(({"service": "servicio-identidad"}, "0")), 0),
            *((200, vector(({"service": sim.SERVICIO}, valor)), 0)
              for valor in ("NaN", "+Inf", "-Inf", "inválido", True, None)),
            (500, vector(({"service": sim.SERVICIO}, "0")), 0),
            (200, {"status": "error"}, 0),
            (200, None, 0),
        ]
        for indice, respuesta in enumerate(respuestas):
            with self.subTest(caso=indice):
                self.peticion.return_value = respuesta
                with self.assertRaises(sim.FalloSimulacion):
                    sim.consultar_prometheus(sim.CONSULTA_OPERATIVA, "service", (sim.SERVICIO,))

    def test_target_down_o_muestra_vieja_no_confirma_recuperacion(self):
        def trabajos(identidad, transacciones):
            return 200, vector(
                ({"job": "servicio-identidad"}, identidad), ({"job": sim.SERVICIO}, transacciones),
            ), 0

        cero = (200, vector(({"service": sim.SERVICIO}, "0")), 0)
        for respuestas in ([cero, trabajos("1", "0")], [cero, trabajos("1", "1"), trabajos("1", "20")]):
            with self.subTest(cantidad=len(respuestas)):
                self.peticion.side_effect = respuestas
                with self.assertRaises(sim.FalloSimulacion):
                    sim.valor_incidente(sim.CONSULTA_OPERATIVA)

    def test_no_inicia_incidente_si_no_hay_suficientes_muestras(self):
        with patch.object(sim, "valor_incidente", return_value=0), patch.object(
            sim, "consultar_prometheus", return_value={"servicio-identidad": 9, sim.SERVICIO: 12},
        ):
            with self.assertRaisesRegex(sim.FalloSimulacion, "al menos 10"):
                sim.preparar_incidente(sim.CONSULTA_SEGURIDAD)

    def test_metricas_previas_distintas_de_cero_deben_recuperarse(self):
        with patch.object(sim, "valor_incidente", return_value=3), patch.object(
            sim, "esperar_metrica", return_value=False,
        ) as esperar:
            with self.assertRaisesRegex(sim.FalloSimulacion, "no se envió la ráfaga"):
                sim.preparar_incidente(sim.CONSULTA_SEGURIDAD)
        comprobar_cero = esperar.call_args.args[1]
        self.assertFalse(comprobar_cero(0.001))
        self.assertTrue(comprobar_cero(0))

    def test_recuperacion_solo_con_cero_real(self):
        reloj = instalar_reloj(self)
        datos = {"maximo": None}
        with patch.object(sim, "valor_incidente", side_effect=[
            sim.FalloSimulacion("sin datos"), 0.0001, 0.0,
        ]) as medir:
            self.assertTrue(sim.esperar_metrica(
                sim.CONSULTA_SEGURIDAD, lambda valor: valor == 0, "= 0", 120, datos,
            ))
        self.assertEqual(reloj.ahora, 110)
        self.assertEqual(medir.call_count, 3)
        self.assertEqual(datos["maximo"], 0.0001)

    def test_limites_de_deteccion_y_recuperacion(self):
        reloj = instalar_reloj(self)
        with patch.object(sim, "valor_incidente", return_value=5) as medir:
            self.assertFalse(sim.esperar_metrica(
                sim.CONSULTA_OPERATIVA, lambda valor: valor > 5, "> 5", 45, desde=reloj.ahora - 5,
            ))
        self.assertEqual(reloj.ahora, 140)
        self.assertEqual(medir.call_count, 8)
        with patch.object(sim, "valor_incidente", side_effect=sim.FalloSimulacion("target DOWN")) as medir:
            self.assertFalse(sim.esperar_metrica(sim.CONSULTA_OPERATIVA, lambda valor: valor == 0, "= 0", 120))
        self.assertEqual(reloj.ahora, 260)
        self.assertEqual(medir.call_count, 24)


class Escenarios(unittest.TestCase):
    def setUp(self):
        self.reloj = instalar_reloj(self)
        self.informar = self.enterContext(patch.object(sim, "informar"))
        self.peticion = self.enterContext(patch.object(sim, "peticion"))
        self.conteos = dict.fromkeys((401, 403, 500), 0)

    def test_solo_cambia_el_primer_caracter_de_la_firma(self):
        self.assertEqual(sim.alterar_firma(TOKEN), "cabecera.cuerpo.Bfirma")
        self.assertEqual(sim.alterar_firma("cabecera.cuerpo.Zfirma"), "cabecera.cuerpo.Afirma")
        with self.assertRaises(sim.FalloSimulacion):
            sim.alterar_firma("cabecera.cuerpo.")

    def test_flujo_normal_valida_y_reutiliza_el_mismo_token(self):
        self.peticion.side_effect = [
            (200, {"access_token": TOKEN, "token_type": "Bearer", "expires_in": 900}, 0),
            (200, {"valid": True, "role": "cliente", "username": CUENTA[0]}, 0),
            (200, {
                "mensaje": "Pago simulado exitoso.", "id_transaccion": "8be213ad-8051-4565-a8dd-2c6fa664831b",
                "monto": 50, "moneda": "USD", "usuario": CUENTA[0], "fecha": "2026-12-12T08:15:00+00:00",
            }, 0),
        ]
        sesion = sim.iniciar_sesion(CUENTA, "cliente", self.conteos)
        sim.pagar(sesion, CUENTA[0], self.conteos)
        login, verificacion, pago = self.peticion.call_args_list
        self.assertEqual(login.args, ("POST", sim.IDENTIDAD + "/auth/login"))
        self.assertEqual(verificacion.kwargs["token"], TOKEN)
        self.assertEqual(pago.kwargs["token"], TOKEN)
        self.assertEqual(pago.kwargs["datos"], sim.PAGO)
        mensajes = [mensaje.args[0] for mensaje in self.informar.call_args_list]
        self.assertFalse(any(TOKEN in mensaje or CUENTA[1] in mensaje for mensaje in mensajes))

    def test_login_rechaza_token_type_o_expiracion_invalidos(self):
        for tipo, vigencia in (("Basic", 900), ("Bearer", 0), ("Bearer", True)):
            with self.subTest(tipo=tipo, vigencia=vigencia):
                self.peticion.return_value = (200, {
                    "access_token": TOKEN, "token_type": tipo, "expires_in": vigencia,
                }, 0)
                with self.assertRaisesRegex(sim.FalloSimulacion, "expiración positiva"):
                    sim.iniciar_sesion(CUENTA, "cliente", self.conteos)

    def test_no_permite_usar_una_cuenta_cliente_como_admin(self):
        self.peticion.side_effect = [
            (200, {"access_token": TOKEN, "token_type": "Bearer", "expires_in": 900}, 0),
            (200, {"valid": True, "role": "cliente", "username": CUENTA[0]}, 0),
        ]
        with self.assertRaisesRegex(sim.FalloSimulacion, "rol admin"):
            sim.iniciar_sesion(CUENTA, "admin", self.conteos)

    def test_seguridad_genera_exactamente_15_401_y_aparte_un_403(self):
        self.peticion.side_effect = [(401, {}, 0)] * 15 + [(403, {"error": "Permisos insuficientes."}, 0)]
        seguimiento = {"maximo": None, "recuperada": None}
        with (
            patch.object(sim, "preparar_incidente") as preparar,
            patch.object(sim, "iniciar_sesion", return_value=(TOKEN, 1000)),
            patch.object(sim, "pagar") as pagar,
            patch.object(sim, "valor_incidente", side_effect=[10, 10.001, 0]) as medir,
        ):
            sim.simular_incidente("Seguridad", CUENTA, self.conteos, seguimiento)
        preparar.assert_called_once_with(sim.CONSULTA_SEGURIDAD)
        peticiones = self.peticion.call_args_list
        self.assertEqual(len(peticiones), 16)
        for intento in peticiones[:15]:
            self.assertEqual(intento.args, ("POST", sim.TRANSACCIONES + "/api/pagos"))
            self.assertEqual(intento.kwargs["datos"], sim.PAGO)
            self.assertEqual(intento.kwargs["token"], "cabecera.cuerpo.Bfirma")
        self.assertEqual(peticiones[15].args, ("GET", sim.TRANSACCIONES + "/api/error"))
        self.assertEqual(peticiones[15].kwargs["token"], TOKEN)
        pagar.assert_called_once_with((TOKEN, 1000), CUENTA[0], self.conteos)
        self.assertEqual(medir.call_count, 3)
        self.assertEqual(seguimiento, {"maximo": 10.001, "recuperada": True})

    def test_operativo_genera_exactamente_8_500_con_jwt_admin(self):
        self.peticion.return_value = (500, {"error": sim.ERROR_SIMULADO}, 0)
        seguimiento = {"maximo": None, "recuperada": None}
        with (
            patch.object(sim, "preparar_incidente"),
            patch.object(sim, "iniciar_sesion", return_value=(TOKEN, 1000)) as login,
            patch.object(sim, "pagar"),
            patch.object(sim, "valor_incidente", side_effect=[5, 5.001, 0]),
        ):
            sim.simular_incidente("Operativo", CUENTA, self.conteos, seguimiento)
        login.assert_called_once_with(CUENTA, "admin", self.conteos)
        self.assertEqual(self.peticion.call_count, 8)
        for intento in self.peticion.call_args_list:
            self.assertEqual(intento.args, ("GET", sim.TRANSACCIONES + "/api/error"))
            self.assertEqual(intento.kwargs["token"], TOKEN)
        self.assertEqual(seguimiento, {"maximo": 5.001, "recuperada": True})

    def test_una_respuesta_inesperada_interrumpe_la_rafaga(self):
        for codigo, datos in ((403, {}), (500, {"error": "otro fallo"})):
            with self.subTest(codigo=codigo):
                self.peticion.reset_mock()
                self.peticion.return_value = codigo, datos, 0
                with self.assertRaisesRegex(sim.FalloSimulacion, "respuesta inesperada"):
                    sim.rafaga("GET", "/api/error", 8, 500, TOKEN, 1000, self.conteos)
                self.peticion.assert_called_once()

    def test_interrumpe_rafaga_que_excede_un_minuto(self):
        def responder(*_args, **_kwargs):
            self.reloj.sleep(20)
            return 500, {"error": sim.ERROR_SIMULADO}, 20

        self.peticion.side_effect = responder
        with self.assertRaisesRegex(sim.FalloSimulacion, "ventana de 1 minuto"):
            sim.rafaga("GET", "/api/error", 8, 500, TOKEN, 1000, self.conteos)
        self.assertEqual(self.peticion.call_count, 3)

    def test_umbral_no_detectado_informa_fallo_sin_repetir_el_incidente(self):
        self.peticion.return_value = (500, {"error": sim.ERROR_SIMULADO}, 0)
        seguimiento = {"maximo": None, "recuperada": None}
        with (
            patch.object(sim, "preparar_incidente"),
            patch.object(sim, "iniciar_sesion", return_value=(TOKEN, 1000)),
            patch.object(sim, "pagar") as pagar,
            patch.object(sim, "esperar_metrica", side_effect=[False, True]),
        ):
            with self.assertRaisesRegex(sim.FalloSimulacion, "umbral > 5 no confirmado"):
                sim.simular_incidente("Operativo", CUENTA, self.conteos, seguimiento)
        self.assertEqual(self.peticion.call_count, 8)
        pagar.assert_called_once()
        self.assertTrue(seguimiento["recuperada"])

    def test_renueva_un_token_que_no_alcanza_para_otra_peticion(self):
        with patch.object(sim, "iniciar_sesion", return_value=(TOKEN, 1000)) as login:
            sesion = sim.renovar_si_necesario((TOKEN, 102), CUENTA, "admin", self.conteos)
        login.assert_called_once_with(CUENTA, "admin", self.conteos)
        self.assertEqual(sesion[1], 1000)

    def test_latencia_calienta_histograma_y_mide_cinco_peticiones_mas(self):
        self.peticion.return_value = (200, {}, 3.25)
        with (
            patch.object(sim, "iniciar_sesion", return_value=(TOKEN, 1000)),
            patch.object(sim.time, "sleep") as esperar,
        ):
            promedio = sim.simular_latencia(CUENTA, self.conteos)
        self.assertEqual(self.peticion.call_count, 6)
        self.assertEqual(esperar.call_args_list, [call(10), call(2), call(2), call(2), call(2)])
        self.assertEqual(promedio, 3.25)

    def test_demostracion_se_detiene_si_un_incidente_no_se_recupera(self):
        with (
            patch.object(sim, "comprobar_salud"),
            patch.object(sim, "pedir_credenciales", return_value=CUENTA),
            patch.object(sim, "iniciar_sesion", return_value=(TOKEN, 1000)),
            patch.object(sim, "pagar"),
            patch.object(sim, "simular_incidente", side_effect=sim.FalloSimulacion("recuperación no confirmada")) as incidentes,
            patch.object(sim, "simular_latencia") as latencia,
            patch.object(sim, "mostrar_resumen") as resumen,
        ):
            sim.ejecutar_escenarios("5")
        incidentes.assert_called_once()
        self.assertEqual(incidentes.call_args.args[0], "Seguridad")
        latencia.assert_not_called()
        estados = resumen.call_args.args[0]
        self.assertEqual(estados, {
            "Flujo normal": "completado", "Seguridad": "incompleto",
            "Operativo": "no ejecutado", "Latencia": "no ejecutado",
        })

    def test_menu_valida_opciones_y_sale_sin_contactar_servicios(self):
        with patch("builtins.input", side_effect=["otro", "0"]), patch("builtins.print"):
            sim.main()
        self.peticion.assert_not_called()
        self.assertIn("Opción inválida", self.informar.call_args_list[0].args[0])


if __name__ == "__main__":
    unittest.main()
