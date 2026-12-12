# Sistema Distribuido con Identidad JWT y Alertas Automáticas de Incidentes en AWS

Proyecto académico que simula una fintech con dos microservicios independientes. En la **etapa 8**, un simulador interactivo automatiza la demostración local del flujo JWT, los incidentes y la latencia. Grafana OSS aprovisiona el dashboard RED y las dos reglas de alerta; la entrega a Telegram se configura manualmente. El despliegue en AWS y la validación final siguen pendientes.

## Tecnologías seleccionadas

- **Python 3.11, Flask y Gunicorn** para ambos microservicios, con un worker por servicio.
- **PyJWT con HS256** para la firma y validación de tokens y **Werkzeug** para los hashes de contraseñas.
- **PostgreSQL 16 y Psycopg 3** para almacenar los datos con consultas parametrizadas.
- **`prometheus-client`** para instrumentar y exponer métricas HTTP en ambos microservicios.
- **Prometheus 3.17.0** para recolectar métricas HTTP y **Grafana OSS 13.4.0** para consultarlas con PromQL.
- **Docker y Docker Compose** para ejecutar el sistema. El destino final será **Amazon EC2 con Ubuntu Server**.
- **Git y GitHub** para el control de versiones.

## Arquitectura de la etapa 8

Los cinco contenedores se comunican por la red de Compose. Los puertos publicados solo son accesibles desde el host local.

| Servicio | Puerto interno | Puerto publicado | Responsabilidad |
| --- | --- | --- | --- |
| `postgres` | `5432` | Sin publicar | Aloja las bases independientes de Identidad y Transacciones. |
| `servicio-identidad` | `5000` | `127.0.0.1:5000` | Autentica y verifica JWT consultando `identidad_db`. |
| `api-transacciones` | `5001` | `127.0.0.1:5001` | Valida JWT localmente y registra los pagos simulados en `transacciones_db`. |
| `prometheus` | `9090` | `127.0.0.1:9090` | Recolecta `/metrics` y conserva el historial de series temporales. |
| `grafana` | `3000` | `127.0.0.1:3000` | Visualiza el dashboard RED, permite consultas desde Explore y evalúa las reglas de alerta. |

| Base y tabla | Esquema | Permisos de aplicación |
| --- | --- | --- |
| `identidad_db.usuarios` | `id INTEGER` identity y clave primaria; `username VARCHAR(100)` único; `password_hash TEXT`; `role VARCHAR(20)` limitado a `admin` o `cliente`. | `identidad_app`: `SELECT`, `INSERT`. |
| `transacciones_db.transacciones` | `id UUID` y clave primaria; `usuario VARCHAR(100)`; `monto NUMERIC(12,2)` positivo; `moneda VARCHAR(3)` limitada a `USD`; `fecha TIMESTAMPTZ`. | `transacciones_app`: `INSERT`. |

Las columnas son obligatorias. Cada rol de aplicación solo puede conectarse a su propia base y carece de privilegios para crear roles o bases. `postgres` administra ambas bases. No hay claves foráneas entre ellas.

## Estructura del repositorio

```text
.
├── .env.example           # Variables de entorno con valores ficticios
├── .gitignore             # Exclusiones de Git para secretos y archivos locales
├── docker-compose.yml     # PostgreSQL, los microservicios, Prometheus y Grafana
├── README.md
├── postgres/init.sql      # Roles, bases, tablas y permisos
├── servicio-identidad/    # Servicio de autenticación y JWT implementado
├── api-transacciones/     # API protegida de transacciones simuladas
├── prometheus/
│   └── prometheus.yml     # Trabajos de recolección y retención de métricas
├── grafana/
│   ├── provisioning/datasources/prometheus.yml
│   ├── provisioning/dashboards/dashboards.yml
│   ├── provisioning/alerting/rules.yml
│   └── dashboards/fintech-red.json
└── scripts/
    ├── simular_incidentes.py
    └── test_simulador.py
```

Los directorios reservados contienen un `.gitkeep` para que Git pueda conservarlos mientras estén vacíos.

## Servicio de Identidad

Al arrancar, Identidad inserta las cuentas de prueba que falten con su rol y un hash de la contraseña. Reiniciar no duplica usuarios ni cambia sus contraseñas o roles. Si una cuenta existente tiene un rol distinto del configurado, el servicio interrumpe el arranque. Cambiar la contraseña de prueba en `.env` no cambia la contraseña de una cuenta ya creada.

### Endpoints

| Método y ruta | Entrada | Respuesta |
| --- | --- | --- |
| `POST /auth/login` | JSON con `username` y `password` | `200` con `access_token`, `token_type` (`Bearer`) y `expires_in` en segundos; `400` ante datos inválidos, `401` ante credenciales incorrectas o `500` si falla la consulta a PostgreSQL. |
| `GET /auth/verify` | `Authorization: Bearer <token>` | `200` con `valid`, `username`, `role` y `exp` (segundos Unix en UTC); `401` con `WWW-Authenticate: Bearer` si el token falta o es inválido, o `500` si falla la consulta a PostgreSQL. |
| `GET /health` | Sin autenticación | `200` con `{"status":"UP","service":"servicio-identidad"}` o `503` con `status: DOWN` si la base no responde. |

Los JWT conservan los claims `sub`, `role`, `iss`, `aud`, `iat` y `exp`, con `iss=servicio-identidad` y `aud=api-transacciones`.

## API de Transacciones

La API no recibe las contraseñas de las cuentas de prueba ni accede a Identidad o a su base de datos. Guarda únicamente pagos simulados aceptados. Las peticiones rechazadas y las simulaciones de fallo o latencia no insertan registros.

### Endpoints y permisos

| Método y ruta | Sin JWT válido | `cliente` | `admin` | Comportamiento |
| --- | --- | --- | --- | --- |
| `POST /api/pagos` | `401` | `200`, `400` o `500` | `200`, `400` o `500` | Recibe `{"monto":50.00,"moneda":"USD"}`. Tras confirmar la inserción devuelve `mensaje`, `id_transaccion` (UUID), `monto` numérico, `moneda`, `usuario` del JWT y `fecha` en UTC. Si falla la escritura o el commit, devuelve `500`. |
| `GET /api/error` | `401` | `403` | `500` | Simula un fallo de conexión con la pasarela de pagos sin detener el servicio. |
| `GET /api/lento` | `401` | `200` | `200` | Simula una respuesta lenta con un retraso de 3 segundos. Durante la espera, el único worker no atiende otras peticiones. |
| `GET /health` | `200` o `503` | `200` o `503` | `200` o `503` | Devuelve `{"status":"UP","service":"api-transacciones"}` o `503` con `status: DOWN` si la base no responde. |

Los endpoints protegidos usan `Authorization: Bearer <token>`. Las respuestas `401` incluyen `WWW-Authenticate: Bearer`; `403` indica que el JWT es válido pero el rol no tiene permiso. Para pagos se admite un objeto JSON con moneda `USD` y un monto numérico finito entre `0.01` y `9999999999.99`, con hasta dos decimales significativos. Por ejemplo, `1.230` se admite y `1.234` se rechaza con `400`.

## Métricas HTTP (RED)

El modelo **RED** observa la **tasa de peticiones** (Rate), los **errores** (Errors) y su **duración** (Duration).

| Métrica | Tipo | Uso |
| --- | --- | --- |
| `http_requests_total` | Counter | Cuenta cada petición instrumentada una vez. Permite calcular la tasa y filtrar errores por código HTTP. |
| `http_request_duration_seconds` | Histogram | Mide la latencia en segundos. El dashboard usa sus buckets para estimar el percentil 95 con `histogram_quantile()`. |

Ambas métricas usan `service` (`servicio-identidad` o `api-transacciones`), `method`, `endpoint` (ruta normalizada de Flask) y `status` (código HTTP como texto). Las muestras `_bucket` incluyen además `le`, el límite superior acumulado del bucket.

`before_request` guarda el inicio en `flask.g` con `time.perf_counter()`. `after_request` usa el código de la respuesta final y registra la duración sin cambiar el cuerpo ni los encabezados. La medición incluye autenticación, autorización, lógica de negocio y PostgreSQL cuando corresponde. Los fallos de consulta, inserción o commit quedan como `500`, igual que el error simulado y los errores inesperados que Flask convierte en respuestas `500`.

Solo se instrumentan `POST /auth/login`, `GET /auth/verify`, `POST /api/pagos`, `GET /api/error` y `GET /api/lento`. `/metrics` y `/health` quedan fuera, incluso cuando el healthcheck devuelve `503`. El endpoint `GET /metrics` no requiere JWT ni consulta PostgreSQL. La exposición no incluye datos de usuarios o pagos, parámetros de consulta, IP ni secretos.

Cada instancia de Flask tiene su propio registro. Las series esperadas del contador se publican en cero desde el arranque para que Prometheus pueda calcular posteriormente incrementos con `increase()`. El histograma empieza a publicar muestras después de la primera observación de cada combinación de etiquetas. Las métricas viven en el proceso de Gunicorn (un worker) y se reinician con él; los usuarios y pagos permanecen en el volumen `postgres_data`.

```powershell
curl.exe http://127.0.0.1:5000/metrics
curl.exe http://127.0.0.1:5001/metrics
```

Ejemplo de exposición:

```text
http_requests_total{endpoint="/api/error",method="GET",service="api-transacciones",status="500"} 0.0
http_request_duration_seconds_bucket{endpoint="/api/lento",le="4.0",method="GET",service="api-transacciones",status="200"} 1.0
```

## Prometheus y Grafana

Compose fija las imágenes oficiales `prom/prometheus:v3.17.0` y `grafana/grafana:13.4.0`, ambas disponibles para `linux/amd64`.

Prometheus lee `prometheus/prometheus.yml` en modo de solo lectura. Recolecta métricas de estos dos trabajos estáticos cada **5 segundos**, con un tiempo máximo de **4,5 segundos** por recolección (`4500ms`) y un intervalo de evaluación de **10 segundos**:

| Trabajo | URL interna |
| --- | --- |
| `servicio-identidad` | `http://servicio-identidad:5000/metrics` |
| `api-transacciones` | `http://api-transacciones:5001/metrics` |

Las métricas conservan las etiquetas emitidas por los microservicios. Prometheus añade `job` para identificar el trabajo de recolección. Las reglas de alerta se evalúan en Grafana.

Al arrancar, Grafana lee `grafana/provisioning/datasources/prometheus.yml` y registra **Prometheus** como fuente predeterminada, con UID `prometheus` y edición deshabilitada. Las consultas se envían desde Grafana a `http://prometheus:9090` mediante su proxy, usando `POST` y un intervalo mínimo de `5s`. El acceso anónimo y el registro público de usuarios están deshabilitados.

### Validar y arrancar solo la observabilidad

Desde la raíz del repositorio, configura `GF_SECURITY_ADMIN_USER` y `GF_SECURITY_ADMIN_PASSWORD` en tu `.env` local. Usa una contraseña propia; estas variables crean la cuenta administrativa inicial de Grafana cuando su volumen está vacío.

```powershell
docker compose config --quiet
$promConfig = (Resolve-Path ./prometheus/prometheus.yml).Path
docker run --rm --network none --tmpfs /prometheus --entrypoint /bin/promtool `
    --mount "type=bind,source=$promConfig,target=/etc/prometheus/prometheus.yml,readonly" `
    prom/prometheus:v3.17.0 check config /etc/prometheus/prometheus.yml
```

Con los tres servicios anteriores ya en marcha, este comando inicia únicamente Prometheus y Grafana:

```powershell
docker compose up -d --no-deps prometheus grafana
docker compose ps
```

1. Abre [Prometheus](http://127.0.0.1:9090) y entra a [Targets](http://127.0.0.1:9090/targets). Tras las primeras recolecciones, los trabajos `servicio-identidad` y `api-transacciones` deben aparecer como `UP`.
2. Abre [Grafana](http://127.0.0.1:3000), inicia sesión con el usuario administrativo y abre **Explore**. Selecciona la fuente **Prometheus**, ejecuta la consulta `up` de abajo y comprueba que devuelve dos series con valor `1`.

### Consultas PromQL

```promql
up{job=~"servicio-identidad|api-transacciones"}
sum by (service) (http_requests_total)
sum by (service, status) (http_requests_total)
sum by (service) (increase(http_requests_total{status=~"401|403"}[1m]))
sum by (service) (increase(http_requests_total{status="500"}[1m]))
histogram_quantile(0.95, sum by (service, le) (rate(http_request_duration_seconds_bucket[5m])))
```

Las dos consultas sobre `http_requests_total` sin `increase()` muestran contadores acumulados. `increase()` estima el incremento dentro de la ventana temporal y puede devolver valores decimales. El p95 necesita peticiones que generen observaciones del histograma y suficientes muestras recolectadas en la ventana de cinco minutos; al inicio puede no haber un resultado útil.

## Dashboard Fintech - Observabilidad RED

El dashboard usa el UID `fintech-red` y la fuente `prometheus`. Abre por defecto los últimos **15 minutos**, se actualiza cada **10 segundos** y usa la zona horaria del navegador. Las gráficas distinguen los servicios tanto por su nombre en la leyenda como por el trazo: continuo para Identidad y discontinuo para Transacciones.

| Panel | Qué muestra |
| --- | --- |
| Disponibilidad de Identidad y de Transacciones | Dos indicadores instantáneos: `UP` si Prometheus pudo recolectar `/metrics`, `DOWN` si el último intento falló y `SIN DATOS` si falta la serie. `UP` no confirma la disponibilidad de PostgreSQL. |
| Peticiones por minuto | Tasa estimada de peticiones HTTP de cada servicio. |
| Errores de seguridad (401/403) | Incremento estimado durante el último minuto. La referencia visual está en **10**; la regla de seguridad evalúa ese umbral por servicio. |
| Errores operativos (HTTP 500) | Incremento estimado durante el último minuto, incluidos los fallos simulados, inesperados y de PostgreSQL. La referencia visual está en **5**; la regla operativa evalúa ese umbral solo para Transacciones. |
| Latencia p95 | Estimación del percentil 95 de la duración en los últimos cinco minutos, expresada en segundos. La referencia visual está en **2 s**. |

Las líneas de referencia son guías del dashboard. Las dos reglas se administran por separado en Grafana Alerting.

### Consultas del dashboard

```promql
up{job="servicio-identidad"}
up{job="api-transacciones"}
sum by (service) (rate(http_requests_total[1m])) * 60
sum by (service) (increase(http_requests_total{status=~"401|403"}[1m]))
sum by (service) (increase(http_requests_total{status="500"}[1m]))
histogram_quantile(0.95, sum by (service, le) (rate(http_request_duration_seconds_bucket[5m])))
```

`rate()` estima el crecimiento del contador por segundo; multiplicar por 60 lo expresa en peticiones por minuto. `increase()` estima cuántas respuestas se sumaron en la ventana y puede devolver decimales. `histogram_quantile()` estima el punto por debajo del cual se encuentra aproximadamente el 95 % de las duraciones observadas a partir de los buckets acumulados; no es un promedio ni un máximo.

Si no hay tráfico en las rutas instrumentadas o faltan muestras del histograma, el p95 se queda sin dato. Las gráficas dejan esos huecos visibles en lugar de rellenarlos con cero.

### Validar y cargar el dashboard

El proveedor `fintech-dashboards`, definido en `grafana/provisioning/dashboards/dashboards.yml`, carga `grafana/dashboards/fintech-red.json` automáticamente en la carpeta **Fintech**. Compose monta ambos directorios en modo de solo lectura. El proveedor vuelve a revisar el directorio cada 30 segundos. Edita el JSON versionado para cambiar el dashboard; no se requiere importarlo ni editarlo desde la interfaz.

Desde la raíz, valida la configuración y recrea solo Grafana para aplicar los montajes:

```powershell
docker compose config --quiet
Get-Content ./grafana/dashboards/fintech-red.json -Raw -Encoding UTF8 | ConvertFrom-Json | Out-Null
docker compose up -d --no-deps --force-recreate grafana
```

El comando conserva `grafana_data` y deja en ejecución los demás servicios. Inicia sesión en [Grafana](http://127.0.0.1:3000) y abre **Dashboards → Fintech → Fintech - Observabilidad RED**.

## Alertas automáticas de incidentes

Los microservicios exponen `/metrics`, Prometheus recolecta cada **5 s** y Grafana evalúa el grupo `fintech-incidentes` cada **10 s**. Grafana Alerting pasa las instancias a la **Notification Policy**, que puede dirigirlas al Contact Point **Telegram - Fintech** configurado desde la interfaz.

| Regla | Alcance | Condición estricta |
| --- | --- | --- |
| `fintech-operativo` — Incidente Operativo - HTTP 500 | Solo `api-transacciones` | **Más de 5** respuestas `500` en 1 minuto. |
| `fintech-seguridad` — Incidente de Seguridad - HTTP 401/403 | Una instancia independiente por servicio | **Más de 10** respuestas `401` o `403` en 1 minuto. |

Consultas instantáneas (operativa y de seguridad, respectivamente):

```promql
sum by (service) (increase(http_requests_total{service="api-transacciones",status="500"}[1m]))
sum by (service) (increase(http_requests_total{status=~"401|403"}[1m]))
```

La consulta **A** devuelve el incremento estimado de la última ventana de un minuto. La expresión **B** (*Threshold*, `IS ABOVE`) aplica el umbral al valor sin redondear y conserva `service`. Ambas reglas tienen *Pending period* y *Keep firing for* en **0 s**. **FIRING** indica que se superó el umbral; **RESOLVED** indica el cierre de una instancia previamente activa. En una recuperación normal, el valor vuelve a ser menor o igual al umbral. Los contadores acumulados **no se reinician**: a medida que las respuestas salen de la ventana móvil, `increase()` disminuye y puede devolver decimales.

Las etiquetas `severity=critical`, `project=fintech` e `incident_type` (`operativo` o `seguridad`) permiten enrutar y clasificar incidentes; Grafana aporta `alertname` y Prometheus aporta `service`. Las anotaciones `summary`, `description`, `valor` (consulta A con dos decimales) y `umbral` dan contexto sin cambiar la identidad de la alerta. Las reglas enlazan al dashboard `fintech-red`, panel **5** para Operaciones y panel **4** para Seguridad.

`NoData` (sin resultados) y `Error` (fallo de evaluación) son estados distintos de los incidentes HTTP; Grafana puede generar `DatasourceNoData` o `DatasourceError` con sus propias etiquetas. Las reglas no rellenan con cero. Si desaparece solo una serie mientras las demás siguen presentes, Grafana puede cerrar esa instancia con motivo `MissingSeries`; ese cierre no confirma una caída real del valor.

### Aplicar el provisioning y comprobar las reglas

El archivo `grafana/provisioning/alerting/rules.yml` versionado en GitHub es la fuente de las dos reglas. Grafana lo carga al iniciar desde un montaje de solo lectura. Desde la raíz del repositorio:

```powershell
docker compose config --quiet
docker compose up -d --no-deps --force-recreate grafana
```

El comando conserva `grafana_data` y no recrea los demás contenedores. En [Grafana](http://127.0.0.1:3000), abre **Alerting → Alert rules → Fintech → fintech-incidentes** y comprueba que haya dos reglas sin pausar, con evaluaciones correctas. Para comprobar la conexión con la fuente de datos, ejecuta las consultas en **Explore → Prometheus** y verifica las etiquetas `service` devueltas.

### Configurar Telegram manualmente

1. En Telegram, abre el contacto oficial **@BotFather**, ejecuta `/newbot` y elige un nombre y un usuario terminado en `bot`. Guarda el token de forma privada.
2. Crea o abre un **grupo privado** de pruebas y añade el bot con permiso para enviar mensajes. Abre el grupo en [Telegram Web A](https://web.telegram.org/a/) y copia el identificador numérico que aparece después de `#` en la URL, incluido su signo negativo y todo el prefijo si empieza con `-100`. Ese es el **Chat ID** del grupo.
3. En Grafana, abre **Alerting → Notification configuration → Contact points** y crea **Telegram - Fintech** con la integración **Telegram**. Introduce el **Bot API Token** y el **Chat ID** solo en el formulario. Deja desactivada la opción **Disable resolved message** para permitir recuperaciones. Usa **Test** para verificar que el grupo recibe una notificación de prueba y guarda el contacto.

Para personalizar el mensaje, abre **Notification templates**, crea un grupo de plantillas y pega este contenido:

```gotemplate
{{ define "fintech.telegram.message" -}}
{{ range .Alerts -}}
{{ if eq .Status "firing" }}FIRING{{ else }}RESOLVED{{ end }} | {{ index .Labels "alertname" }}
Severidad: {{ or (index .Labels "severity") "N/D" }}
Servicio: {{ or (index .Labels "service") "N/D" }}
Descripción: {{ or (index .Annotations "description") "N/D" }}
Valor: {{ or (index .Annotations "valor") "N/D" }}
Umbral: {{ or (index .Annotations "umbral") "N/D" }}

{{ end -}}
{{ end }}
```

Guarda el grupo. En el contacto **Telegram - Fintech**, abre **Optional settings**, selecciona **Parse Mode: None** y escribe `{{ template "fintech.telegram.message" . }}` en **Message**. Guarda y vuelve a probar; la notificación de prueba puede mostrar `N/D` en campos que solo existen para las alertas del proyecto.

En **Notification policies**, añade una política hija de la raíz con los dos matchers `severity = critical` y `project = fintech`, y selecciona **Telegram - Fintech** como Contact Point. Activa **Override grouping** y **Override general timings**:

| Campo | Valor |
| --- | --- |
| Group by | `alertname`, `service` |
| Group wait | `5s` |
| Group interval | `30s` |
| Repeat interval | `5m` |

Guarda la política y confirma que una política hermana anterior no capture los incidentes antes de llegar a ella. El grupo de reglas usa esta política; no se asigna un contacto directamente a ninguna regla.

**Credenciales:** no pongas el token, el Chat ID, contraseñas ni JWT en Git, capturas, comandos compartidos o exportaciones. En una nueva instancia de Grafana en AWS, las reglas se cargarán desde los archivos de GitHub; configura allí manualmente el Contact Point, la plantilla y la Notification Policy.

### Pruebas manuales controladas en localhost

Con las reglas evaluándose y Prometheus recolectando normalmente, ejecuta las pruebas por separado. Primero, genera **15 respuestas `401`** del Servicio de Identidad por falta de JWT:

```powershell
1..15 | ForEach-Object {
    curl.exe -sS -o NUL -w "%{http_code}\n" http://127.0.0.1:5000/auth/verify
}
```

Después de observar la recuperación, autentícate con una cuenta de prueba con rol **admin** y genera **8 respuestas `500`** en el endpoint de simulación. El JWT queda en memoria de PowerShell:

```powershell
$cuentaAdmin = Get-Credential -Message 'Ingresa la cuenta admin de prueba'
$sesionAdmin = Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:5000/auth/login' `
    -ContentType 'application/json' -Body (@{
        username = $cuentaAdmin.UserName
        password = $cuentaAdmin.GetNetworkCredential().Password
    } | ConvertTo-Json)
$cabecerasAdmin = @{ Authorization = "Bearer $($sesionAdmin.access_token)" }

try {
    1..8 | ForEach-Object {
        try {
            $respuesta = Invoke-WebRequest -UseBasicParsing -Uri 'http://127.0.0.1:5001/api/error' `
                -Headers $cabecerasAdmin -ErrorAction Stop
            $codigo = [int]$respuesta.StatusCode
        } catch {
            if ($null -eq $_.Exception.Response) { throw 'No se recibió una respuesta HTTP.' }
            $codigo = [int]$_.Exception.Response.StatusCode
        }
        if ($codigo -ne 500) { throw "Se esperaba HTTP 500; se recibió $codigo." }
        $codigo
    }
} finally {
    Remove-Variable cuentaAdmin, sesionAdmin, cabecerasAdmin
}
```

Tras cada ráfaga, comprueba **Firing** en Grafana después de la siguiente recolección y evaluación. Deja de enviar peticiones y espera a que los errores salgan de la ventana de un minuto. La instancia debe volver a **Normal**; si Telegram está configurado, verifica **FIRING** y después **RESOLVED**, teniendo en cuenta los tiempos de agrupación. La prueba de un Contact Point por sí sola no comprueba el enrutamiento de una alerta real.

## Simulador interactivo de incidentes

El simulador de la etapa 8 reproduce la demostración del laboratorio y comprueba los umbrales y la recuperación mediante Prometheus. Requiere **Python 3.11**, una terminal interactiva y el sistema Compose activo. Usa solo la biblioteca estándar y las URLs locales de Identidad (`127.0.0.1:5000`), Transacciones (`127.0.0.1:5001`) y Prometheus (`127.0.0.1:9090`). En el futuro, se ejecutará desde la sesión SSH de la instancia EC2 con esas mismas URLs locales.

Desde la raíz del repositorio en Windows:

```powershell
py -3.11 scripts/simular_incidentes.py
py -3.11 -m unittest discover -s scripts -p test_simulador.py -v
```

En Ubuntu, con Python 3.11 disponible:

```bash
python3.11 scripts/simular_incidentes.py
python3.11 -m unittest discover -s scripts -p test_simulador.py -v
```

| Opción | Escenario | Resultado esperado |
| --- | --- | --- |
| `1` | Flujo normal: login y verificación del cliente, seguidos de un pago de USD 50.00. | HTTP `200` en los tres pasos; se muestra el UUID del pago. |
| `2` | Seguridad: 15 pagos rechazados usando una copia del JWT con firma inválida, más una llamada independiente con un JWT válido de cliente a `/api/error`. | 15 respuestas `401` y una `403`; incremento **mayor que 10**, pago válido `200` y recuperación a cero. |
| `3` | Operativo: ocho llamadas a `/api/error` con un JWT de administrador verificado. | Ocho respuestas `500` simuladas, incremento **mayor que 5**, pago válido `200` y recuperación a cero. |
| `4` | Latencia: una petición a `/api/lento`, 10 s de espera y cinco peticiones adicionales secuenciales, separadas por 2 s. | Seis respuestas `200` y un promedio medido por el cliente. Este no es el p95 de Prometheus y no hay una regla de alerta por latencia. |
| `5` | Demostración completa: ejecuta las opciones 1 a 4 en orden y presenta un resumen. | Se detiene con un resumen parcial si falla un escenario, incluida la recuperación de cualquiera de los incidentes. |
| `0` | Salir. | Finaliza sin detener contenedores. |

Las cuentas de prueba proponen los nombres `cliente` y `admin`, que pueden cambiarse en el menú. Las contraseñas se introducen sin eco mediante `getpass`; el simulador no lee `.env` y conserva las credenciales y los JWT solo en memoria. Aborta con `Ctrl+C` si necesitas interrumpir la demostración. No compartas contraseñas ni JWT. **Cada pago válido queda registrado en PostgreSQL como dato de laboratorio**, incluidos los pagos de recuperación. Si se pierde la respuesta de un pago, el simulador no lo reintenta automáticamente.

### Cómo se comprueban los incidentes

Antes de cada escenario se verifica que ambos `/health` respondan `200 UP`. Antes de una ráfaga, también se comprueba que los dos targets estén `UP`, que la última recolección no tenga más de 15 s, que haya al menos 10 scrapes exitosos por target en el último minuto y que la métrica del incidente esté en cero. Si la métrica sigue por encima de cero por tráfico anterior, se espera hasta 120 s antes de cancelar el inicio.

El script ejecuta estas consultas instantáneas en `/api/v1/query`:

```promql
up{job=~"servicio-identidad|api-transacciones"}
time() - timestamp(up{job=~"servicio-identidad|api-transacciones"})
sum_over_time(up{job=~"servicio-identidad|api-transacciones"}[1m])
sum by (service) (increase(http_requests_total{status=~"401|403"}[1m]))
sum by (service) (increase(http_requests_total{service="api-transacciones",status="500"}[1m]))
```

El simulador selecciona `service="api-transacciones"` en las consultas de incidentes. Cada ráfaga debe terminar en menos de 60 s. Después consulta cada 5 s: hasta **45 s** para observar que se superó el umbral y, tras el pago posterior, hasta **120 s** para observar un cero real. Una serie ausente, un `NaN` o un fallo de recolección no cuentan como recuperación. `increase()` estima los incrementos de la ventana móvil; no es necesario reiniciar los contadores. El resumen indica las respuestas observadas, los máximos durante la detección y recuperación, las comprobaciones pendientes y la duración total.

Las pruebas unitarias usan mocks y no requieren Docker, credenciales ni conexión. Al ejecutar la demostración real, verifica **FIRING** y **RESOLVED** en el chat privado de Telegram y contrástalos con las horas mostradas en la terminal. El simulador comprueba métricas; no consulta el estado interno de Grafana ni confirma la entrega de mensajes.

## Variables de entorno y Docker Compose

Configura manualmente el `.env` local de la raíz con `.env.example` como referencia. Sustituye los secretos ficticios y usa tres contraseñas distintas para PostgreSQL. Compose pasa a cada contenedor únicamente las variables que necesita.

| Variable | Valor esperado |
| --- | --- |
| `POSTGRES_PASSWORD` | Contraseña de administración de `postgres`. |
| `IDENTIDAD_DB_PASSWORD`, `TRANSACCIONES_DB_PASSWORD` | Contraseñas independientes de `identidad_app` y `transacciones_app`. |
| `JWT_SECRET`, `JWT_ALGORITHM` | Clave aleatoria de al menos 32 bytes en UTF-8 y algoritmo `HS256`. Se comparten entre los microservicios. |
| `JWT_EXPIRATION_MINUTES` | Entero positivo para Identidad. La plantilla propone `15`. |
| `TEST_ADMIN_USERNAME`, `TEST_CLIENTE_USERNAME` | Nombres distintos, con hasta 100 caracteres. Se comparten entre los microservicios. |
| `TEST_ADMIN_PASSWORD`, `TEST_CLIENTE_PASSWORD` | Contraseñas iniciales de las cuentas de prueba. Solo se pasan a Identidad. |
| `GF_SECURITY_ADMIN_USER`, `GF_SECURITY_ADMIN_PASSWORD` | Usuario y contraseña iniciales de administración. Solo se pasan a Grafana. |

Compose proporciona `DB_HOST=postgres`, `DB_PORT=5432` y el `DB_NAME`, `DB_USER` y `DB_PASSWORD` propios de cada microservicio.

Desde la raíz del repositorio:

```powershell
docker compose config --quiet
docker compose up --build --wait
docker compose ps
```

Compose espera el healthcheck de PostgreSQL antes de arrancar los microservicios. Si los puertos locales `5000` o `5001` están ocupados, identifica primero qué contenedores los usan.

| Volumen | Datos que conserva al recrear los contenedores |
| --- | --- |
| `postgres_data` | Bases, roles y tablas de Identidad y Transacciones. |
| `prometheus_data` | Series temporales almacenadas en `/prometheus`, con una retención de 7 días. |
| `grafana_data` | Usuarios, dashboard, reglas y configuración de notificaciones en `/var/lib/grafana`. El dashboard y las reglas se aprovisionan desde los archivos versionados. |

La imagen oficial de PostgreSQL ejecuta `postgres/init.sql` **solo al inicializar un volumen vacío**. Editar SQL o las contraseñas de PostgreSQL en `.env` no actualiza un volumen inicializado. Si la primera inicialización falla y el volumen queda incompleto, inspecciona el volumen antes de volver a iniciar. Conserva el nombre del proyecto de Compose para seguir usando sus volúmenes. **`docker compose down -v` elimina los volúmenes y sus datos.**

Con PostgreSQL ya activo y saludable, se pueden reconstruir y actualizar solo los dos microservicios:

```powershell
docker compose build servicio-identidad api-transacciones
docker compose up -d --no-deps --wait servicio-identidad api-transacciones
```

El primer comando solo construye imágenes. El segundo aplica las imágenes nuevas a los dos microservicios sin recrear PostgreSQL ni eliminar su volumen.

## Pruebas unitarias

Desde PowerShell, con las imágenes construidas. Los archivos de prueba se montan en modo de solo lectura; `--network none` deja las pruebas aisladas. Usan mocks y datos ficticios sin montar `.env`.

```powershell
$auth = (Resolve-Path ./servicio-identidad/test_auth.py).Path
$dbIdentidad = (Resolve-Path ./servicio-identidad/test_database.py).Path
$metricsIdentidad = (Resolve-Path ./servicio-identidad/test_metrics.py).Path
docker run --rm --network none `
    --mount "type=bind,source=$auth,target=/app/test_auth.py,readonly" `
    --mount "type=bind,source=$dbIdentidad,target=/app/test_database.py,readonly" `
    --mount "type=bind,source=$metricsIdentidad,target=/app/test_metrics.py,readonly" `
    fintech-identidad:db python -m unittest -v test_auth test_database test_metrics

$api = (Resolve-Path ./api-transacciones/test_api.py).Path
$dbTransacciones = (Resolve-Path ./api-transacciones/test_database.py).Path
$metricsTransacciones = (Resolve-Path ./api-transacciones/test_metrics.py).Path
docker run --rm --network none `
    --mount "type=bind,source=$api,target=/app/test_api.py,readonly" `
    --mount "type=bind,source=$dbTransacciones,target=/app/test_database.py,readonly" `
    --mount "type=bind,source=$metricsTransacciones,target=/app/test_metrics.py,readonly" `
    fintech-transacciones:db python -m unittest -v test_api test_database test_metrics
```

## Pruebas de integración con PostgreSQL

Ejecuta estas comprobaciones sobre tu entorno de laboratorio. Primero verifica las dos cuentas iniciales sin consultar sus hashes:

```powershell
docker compose exec -T postgres psql -X -U postgres -d identidad_db -c 'SELECT id, username, role FROM usuarios ORDER BY username;'
```

Obtén un JWT de Identidad, verifícalo y registra un pago simulado:

```powershell
$identidad = 'http://127.0.0.1:5000'
$transacciones = 'http://127.0.0.1:5001'
Invoke-RestMethod "$identidad/health"
Invoke-RestMethod "$transacciones/health"

$cuenta = Get-Credential -Message 'Ingresa una cuenta del Servicio de Identidad'
$loginBody = @{
    username = $cuenta.UserName
    password = $cuenta.GetNetworkCredential().Password
} | ConvertTo-Json
$login = Invoke-RestMethod -Method Post -Uri "$identidad/auth/login" `
    -ContentType 'application/json' -Body $loginBody
$authHeaders = @{ Authorization = "Bearer $($login.access_token)" }

Invoke-RestMethod "$identidad/auth/verify" -Headers $authHeaders
$pago = Invoke-RestMethod -Method Post -Uri "$transacciones/api/pagos" `
    -Headers $authHeaders -ContentType 'application/json' -Body '{"monto":50.00,"moneda":"USD"}'
$idPago = [guid]$pago.id_transaccion
docker compose exec -T postgres psql -X -U postgres -d transacciones_db `
    -c "SELECT id, usuario, monto, moneda, fecha FROM transacciones WHERE id = '$idPago';"
```

Comprueba que solo el rol correspondiente tiene `CONNECT` en cada base. Se espera `t | f` para `identidad_app` y `f | t` para `transacciones_app`:

```powershell
docker compose exec -T postgres psql -X -U postgres -d postgres -c "
SELECT rolname,
       has_database_privilege(rolname, 'identidad_db', 'CONNECT') AS identidad,
       has_database_privilege(rolname, 'transacciones_db', 'CONNECT') AS transacciones
FROM pg_roles WHERE rolname IN ('identidad_app', 'transacciones_app') ORDER BY rolname;"
```

Para verificar persistencia, reinicia Identidad y repite la consulta de usuarios: los ID y roles deben coincidir y no deben aparecer duplicados. Después recrea los contenedores del proyecto conservando el volumen y consulta de nuevo ambas tablas. El mismo UUID debe seguir presente:

```powershell
docker compose restart servicio-identidad
docker compose exec -T postgres psql -X -U postgres -d identidad_db -c 'SELECT id, username, role FROM usuarios ORDER BY username;'
docker compose up -d --force-recreate --wait
docker compose exec -T postgres psql -X -U postgres -d identidad_db -c 'SELECT id, username, role FROM usuarios ORDER BY username;'
docker compose exec -T postgres psql -X -U postgres -d transacciones_db `
    -c "SELECT id, usuario, monto, moneda, fecha FROM transacciones WHERE id = '$idPago';"
```
