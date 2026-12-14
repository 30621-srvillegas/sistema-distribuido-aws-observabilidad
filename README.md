# Sistema Distribuido con Identidad JWT y Alertas Automáticas de Incidentes en AWS

## 1. Descripción del proyecto

Laboratorio académico que simula una fintech con un servicio de identidad y una API de pagos. El proyecto se ejecuta mediante Docker Compose en Amazon EC2 con Ubuntu Server y también puede reproducirse localmente. Prometheus recolecta las métricas, Grafana muestra el dashboard RED y evalúa los incidentes, y Telegram recibe las notificaciones de activación y recuperación.

## 2. Objetivos y alcance

- Autenticar cuentas de laboratorio con JWT y autorizar operaciones según el rol `admin` o `cliente`.
- Mantener usuarios y pagos simulados en bases separadas, con permisos propios para cada servicio.
- Observar la tasa de peticiones, los errores y la latencia; detectar incidentes de seguridad y operativos.
- Reproducir un flujo normal, dos incidentes con recuperación y latencia elevada mediante un simulador interactivo.

## 3. Arquitectura

El despliegue utiliza **cinco contenedores** en una sola instancia Amazon EC2 con Ubuntu Server. Los contenedores se comunican por la red de Compose.

```mermaid
flowchart LR
    Admin["Administrador remoto"]
    SG["Security Group: TCP 22 solo desde la IP del administrador"]
    Telegram["Bot de Telegram y grupo privado"]

    subgraph EC2["Amazon EC2 · Ubuntu Server"]
        Cliente["Cliente o simulador del laboratorio en localhost"]
        SSH["SSH: túneles a los puertos de loopback"]
        subgraph Compose["Docker Compose · cinco contenedores"]
            Identidad["servicio-identidad"]
            API["api-transacciones<br/>Validación local del JWT"]
            DB["postgres<br/>identidad_db y transacciones_db"]
            Prometheus["prometheus"]
            subgraph Grafana["grafana"]
                RED["Dashboard RED"]
                Alertas["Grafana Alerting"]
                Politica["Notification Policy"]
            end
        end
    end

    Cliente -->|"POST /auth/login"| Identidad
    Identidad -->|"JWT firmado con HS256"| Cliente
    Cliente -->|"Authorization: Bearer"| API
    Identidad -->|"identidad_db"| DB
    API -->|"transacciones_db"| DB
    Prometheus -->|"GET /metrics"| Identidad
    Prometheus -->|"GET /metrics"| API
    RED -->|"PromQL"| Prometheus
    Alertas -->|"Evaluación PromQL"| Prometheus
    Alertas --> Politica
    Politica -->|"FIRING y RESOLVED"| Telegram
    Admin -->|"SSH"| SG
    SG --> SSH
    SSH -->|"127.0.0.1:3000"| RED
    SSH -->|"127.0.0.1:9090"| Prometheus
```

| Servicio | Puerto interno | Puerto publicado en el host |
| --- | --- | --- |
| `postgres` | `5432` | Sin publicar |
| `servicio-identidad` | `5000` | `127.0.0.1:5000` |
| `api-transacciones` | `5001` | `127.0.0.1:5001` |
| `prometheus` | `9090` | `127.0.0.1:9090` |
| `grafana` | `3000` | `127.0.0.1:3000` |

## 4. Tecnologías utilizadas

| Componente | Versión o imagen |
| --- | --- |
| Python | 3.11 (`python:3.11-slim`); simulador con la biblioteca estándar |
| Flask, Gunicorn y Werkzeug | `3.1.3`, `27.0.1` y `3.1.9`, respectivamente |
| PyJWT | `2.15.1`, con firma HS256 |
| Psycopg | `psycopg[binary]==3.3.10` |
| PostgreSQL | 16 (`postgres:16`) |
| Cliente de métricas | `prometheus-client==0.26.0` |
| Prometheus | `prom/prometheus:v3.17.0` |
| Grafana OSS | `grafana/grafana:13.4.0` |
| Orquestación y despliegue | Docker Engine y Docker Compose en Amazon EC2 con Ubuntu Server |

Los dos microservicios ejecutan Gunicorn con un worker y un usuario sin privilegios de root. Las notificaciones se envían mediante la integración de Telegram de Grafana.

## 5. Estructura del repositorio

```text
.
├── .env.example
├── .gitattributes
├── .gitignore
├── docker-compose.yml
├── README.md
├── servicio-identidad/    # Flask, JWT, PostgreSQL, métricas y pruebas
├── api-transacciones/     # API de pagos simulados y pruebas
├── postgres/init.sql
├── prometheus/prometheus.yml
├── grafana/
│   ├── dashboards/fintech-red.json
│   └── provisioning/
│       ├── alerting/rules.yml
│       ├── dashboards/dashboards.yml
│       └── datasources/prometheus.yml
└── scripts/
    ├── simular_incidentes.py
    └── test_simulador.py
```

## 6. Servicio de identidad y autenticación JWT

| Método y ruta | Entrada | Respuesta |
| --- | --- | --- |
| `POST /auth/login` | JSON con `username` y `password` | `200` con `access_token`, `token_type` (`Bearer`) y `expires_in` en segundos; `400` si el cuerpo o los campos son inválidos, `401` si las credenciales son incorrectas o `500` si falla PostgreSQL. |
| `GET /auth/verify` | `Authorization: Bearer <token>` | `200` con `valid`, `username`, `role` y `exp`; `401` si falta el JWT o no es válido, o `500` si falla PostgreSQL. |
| `GET /health` | Sin autenticación | `200` con `status: UP` o `503` con `status: DOWN` si no responde la base de datos. Incluye `service`. |
| `GET /metrics` | Sin autenticación | `200` con las métricas en formato Prometheus. |

Identidad firma los JWT con **HS256**. Los claims son `sub` (usuario), `role`, `iss` (`servicio-identidad`), `aud` (`api-transacciones`), `iat` y `exp` (tiempos Unix). La vigencia se configura con `JWT_EXPIRATION_MINUTES`; la plantilla propone **15 minutos**. Identidad verifica la firma, el vencimiento, el emisor, la audiencia y que la cuenta y su rol coincidan con `identidad_db`. Un `401` por JWT inválido o ausente incluye `WWW-Authenticate: Bearer`.

## 7. API de transacciones y autorización por roles

Los endpoints protegidos requieren `Authorization: Bearer <token>`. La API verifica el JWT localmente con la clave compartida y comprueba la correspondencia entre el usuario del token y las cuentas y roles configurados. No accede a Identidad ni a su base de datos.

| Método y ruta | Rol | Respuesta |
| --- | --- | --- |
| `POST /api/pagos` | `admin`, `cliente` | `200` tras confirmar el pago simulado; `400` si los datos no son válidos o `500` si falla la persistencia. |
| `GET /api/error` | Solo `admin` | `500` simulado; `403` para un `cliente` autenticado. No detiene el servicio. |
| `GET /api/lento` | `admin`, `cliente` | `200` tras una espera de tres segundos. |
| `GET /health` | Sin autenticación | `200` con `status: UP` o `503` con `status: DOWN` si no responde la base de datos. Incluye `service`. |
| `GET /metrics` | Sin autenticación | `200` con las métricas en formato Prometheus. |

Los endpoints protegidos devuelven `401` con `WWW-Authenticate: Bearer` si falta el JWT o no es válido. `403` indica que el JWT es válido pero el rol no tiene permiso. Un pago acepta, por ejemplo, `{"monto":50.00,"moneda":"USD"}`. El monto debe ser finito, entre `0.01` y `9999999999.99` y con hasta dos cifras decimales significativas. La respuesta incluye `mensaje`, `id_transaccion` (UUID), `monto`, `moneda`, `usuario` y `fecha` en UTC. Los rechazos y las simulaciones de error o latencia no registran pagos.

## 8. PostgreSQL y persistencia

Un solo servidor PostgreSQL mantiene dos bases independientes:

| Base y tabla | Datos | Permisos del rol de aplicación |
| --- | --- | --- |
| `identidad_db.usuarios` | ID entero, nombre único, hash de contraseña y rol `admin` o `cliente`. | `identidad_app`: `SELECT`, `INSERT`. |
| `transacciones_db.transacciones` | UUID, usuario, `monto NUMERIC(12,2)`, moneda USD y `fecha TIMESTAMPTZ`. | `transacciones_app`: `INSERT`. |

Cada rol de aplicación solo puede conectarse a su base y no puede crear roles ni bases. Los microservicios usan consultas parametrizadas con Psycopg. Identidad almacena hashes de Werkzeug; Transacciones valida los montos con `Decimal` y confirma la inserción antes de devolver `200`.

`postgres/init.sql` crea las bases, roles y tablas **solo al inicializar un volumen vacío**. Al arrancar, Identidad inserta las cuentas de prueba que falten sin duplicar usuarios ni sobrescribir sus contraseñas o roles. Si un rol existente no coincide con el configurado, el servicio no arranca. Editar las contraseñas en `.env` no modifica las cuentas ni las credenciales de una base ya inicializada.

| Volumen | Datos persistentes |
| --- | --- |
| `postgres_data` | Bases, roles, usuarios y pagos. |
| `prometheus_data` | Series temporales, con una retención de 7 días. |
| `grafana_data` | Usuarios, dashboard, reglas y configuración manual de notificaciones. |

Las [pruebas de integración](#15-pruebas-unitarias-y-de-integración) incluyen consultas de solo lectura para comprobar usuarios, permisos y pagos sin mostrar hashes.

## 9. Configuración del entorno

En una instalación nueva, usa `.env.example` como base para el archivo `.env` de la raíz y reemplaza los valores ficticios por secretos independientes. Si ya existe un `.env`, consérvalo.

| Variables | Uso |
| --- | --- |
| `POSTGRES_PASSWORD`, `IDENTIDAD_DB_PASSWORD`, `TRANSACCIONES_DB_PASSWORD` | Tres contraseñas distintas para `postgres`, `identidad_app` y `transacciones_app`. |
| `JWT_SECRET`, `JWT_ALGORITHM` | Clave aleatoria de al menos 32 bytes en UTF-8, compartida entre los microservicios; algoritmo `HS256`. |
| `JWT_EXPIRATION_MINUTES` | Vigencia del JWT en minutos; entero positivo. |
| `TEST_ADMIN_USERNAME`, `TEST_CLIENTE_USERNAME` | Nombres distintos de hasta 100 caracteres. |
| `TEST_ADMIN_PASSWORD`, `TEST_CLIENTE_PASSWORD` | Contraseñas de las cuentas iniciales; solo se pasan a Identidad. |
| `GF_SECURITY_ADMIN_USER`, `GF_SECURITY_ADMIN_PASSWORD` | Credenciales del administrador inicial de Grafana; se usan al inicializar su volumen por primera vez. |

Compose suministra `DB_HOST=postgres`, `DB_PORT=5432`, el nombre de la base, el rol y la contraseña adecuados para cada microservicio. El token y el Chat ID de Telegram se configuran únicamente en Grafana.

En Windows, para crear la copia inicial, ejecuta `if (-not (Test-Path .env)) { Copy-Item .env.example .env }` en PowerShell y edita el archivo localmente. En Ubuntu puedes usar el generador de la [sección de EC2](#14-despliegue-en-aws-ec2), que asigna permisos `600` sin imprimir los valores.

## 10. Ejecución local con Docker Compose

Desde la raíz, con Docker Compose disponible y el `.env` preparado:

```console
docker compose config --quiet
docker compose up -d --build --wait --wait-timeout 180
docker compose ps
```

Compose espera el healthcheck de PostgreSQL antes de iniciar los microservicios. Comprueba `http://127.0.0.1:5000/health` y `http://127.0.0.1:5001/health`: ambos deben devolver `200` y `status: UP`. Grafana está en [localhost:3000](http://127.0.0.1:3000) y Prometheus en [localhost:9090](http://127.0.0.1:9090). Si algún puerto está ocupado, identifica el proceso que lo usa antes de arrancar.

## 11. Prometheus y dashboard RED

Prometheus consulta `/metrics` de ambos microservicios cada **5 s** con un timeout de **4.5 s**. Comprueba que los targets `servicio-identidad` y `api-transacciones` estén `UP` en [Status → Targets](http://127.0.0.1:9090/targets). Los servicios publican `http_requests_total` y `http_request_duration_seconds` con las etiquetas `service`, `method`, `endpoint` y `status`. `/health` y `/metrics` no se incluyen en el recuento.

En Grafana, abre **Dashboards → Fintech → Fintech - Observabilidad RED** (`fintech-red`). El aprovisionamiento configura la fuente `prometheus`, con destino interno `http://prometheus:9090`. El dashboard muestra los últimos 15 minutos y se actualiza cada 10 segundos. RED reúne **tasa de peticiones, errores y duración**:

| Panel | Interpretación |
| --- | --- |
| Disponibilidad de Identidad y de Transacciones | Dos indicadores instantáneos: `UP`, `DOWN` o `SIN DATOS`. `up` mide la recolección de Prometheus, no el estado de PostgreSQL. |
| Peticiones por minuto | Tasa estimada por servicio. |
| Errores de seguridad (401/403) | Incremento estimado en el último minuto; referencia visual de 10. |
| Errores operativos (HTTP 500) | Incremento estimado por servicio en el último minuto; referencia visual de 5. |
| Latencia p95 | Percentil 95 estimado en los últimos 5 minutos, en segundos; referencia visual de 2 s. No tiene regla de alerta. |

Consultas del dashboard, en el mismo orden:

```promql
up{job="servicio-identidad"}
up{job="api-transacciones"}
sum by (service) (rate(http_requests_total[1m])) * 60
sum by (service) (increase(http_requests_total{status=~"401|403"}[1m]))
sum by (service) (increase(http_requests_total{status="500"}[1m]))
histogram_quantile(0.95, sum by (service, le) (rate(http_request_duration_seconds_bucket[5m])))
```

`rate()` estima el cambio por segundo; `increase()` estima el cambio acumulado en la ventana y puede devolver decimales. El p95 se calcula a partir de buckets y requiere tráfico y muestras suficientes. Los valores ausentes se muestran como huecos. Para consultar ambas recolecciones en **Grafana → Explore → Prometheus**, ejecuta `up{job=~"servicio-identidad|api-transacciones"}` y comprueba que las dos series valgan `1`.

El JSON versionado es la fuente de configuración del dashboard: Grafana carga el archivo en modo de solo lectura y comprueba cambios cada 30 segundos.

## 12. Grafana Alerting y Telegram

Grafana aprovisiona la fuente de datos, el dashboard y las dos reglas del grupo `fintech-incidentes`. El grupo se evalúa cada **10 s**, con **Pending period: 0 s** y **Keep firing for: 0 s**.

| Regla | Umbral estricto durante el último minuto | Alcance |
| --- | --- | --- |
| `fintech-seguridad` | Más de 10 respuestas HTTP `401` o `403` | Una instancia por microservicio. |
| `fintech-operativo` | Más de 5 respuestas HTTP `500` | Exclusivamente `api-transacciones`. |

```promql
sum by (service) (increase(http_requests_total{status=~"401|403"}[1m]))
sum by (service) (increase(http_requests_total{service="api-transacciones",status="500"}[1m]))
```

La condición Threshold aplica `IS ABOVE` al valor sin redondear. Conserva `service` y las etiquetas de enrutamiento `severity=critical` y `project=fintech`, además de `incident_type`. El valor se redondea a dos decimales únicamente en la anotación `valor`. Las alertas enlazan a `fintech-red`, panel 4 para seguridad y panel 5 para operativos.

**FIRING** indica que se superó el umbral. **RESOLVED** identifica el cierre de una instancia activa: con recolección normal, el valor vuelve al umbral o por debajo cuando los errores salen de la ventana, sin reiniciar los contadores. Los estados `NoData` y `Error` se distinguen de los incidentes HTTP. Si desaparece una serie, un cierre por `MissingSeries` no demuestra una recuperación real.

### Configuración manual por instalación

Realiza los pasos de Telegram en el navegador y ejecuta los bloques de PowerShell en Windows, en orden y en la misma sesión, con acceso a Internet. Si el laboratorio está en EC2, estos comandos se ejecutan en el equipo administrador, fuera de la sesión SSH. Los nombres e identificadores de ejemplo son ficticios; sustitúyelos por los de tu instalación.

#### 12.1. Crear el bot de Telegram y obtener el token

1. Inicia sesión en [Telegram Web](https://web.telegram.org/k/) o en la aplicación de Telegram.
2. Busca el contacto oficial y verificado [@BotFather](https://t.me/BotFather) y abre la conversación.
3. Presiona **Start** o envía `/start` para iniciar la conversación. Después, envía `/newbot`.
4. Cuando BotFather solicite el nombre visible del bot, introduce un nombre descriptivo, por ejemplo, `Fintech AWS Observabilidad`.
5. Cuando solicite el nombre de usuario (*username*), introduce uno único terminado en `bot`, por ejemplo, `FintechObservabilidad2026_bot`. Si ya está ocupado, elige otro.
6. BotFather confirmará la creación del bot y proporcionará un enlace para acceder a él y un **HTTP API Token**. Copia el token completo, incluido el signo `:` que separa sus dos partes. Este token autentica al bot ante la API de Telegram; no es el nombre de usuario ni el Chat ID.

Guarda el token de forma privada. No lo incluyas en el código fuente, `.env.example`, capturas del informe ni commits. Si se expone, ejecuta `/revoke` en BotFather, selecciona el bot y utiliza el nuevo token que se genere. No es necesario crear otro bot ni otro grupo.

#### 12.2. Crear el grupo y obtener el Chat ID

1. En Telegram Web, utiliza el botón de nuevo chat (icono de lápiz) y selecciona **New Group**.
2. Busca el username del bot recién creado y añádelo como miembro. Asigna al grupo el nombre `Fintech - SRE y SecOps`, finaliza su creación y conserva el tipo de grupo **privado**, sin un enlace público. Comprueba que el bot figure entre los miembros y tenga permiso para enviar mensajes; no necesita ser administrador para este procedimiento.
3. Desde tu cuenta de Telegram, dentro del grupo, envía `/start@FintechObservabilidad2026_bot`, sustituyendo el username de ejemplo por el real, sin repetir el signo `@`. Este comando dirigido al bot se recibe incluso con el modo de privacidad activado. No es necesario que el bot responda: Grafana se encargará de enviar las notificaciones.
4. Desde PowerShell, verifica el token mediante `getMe`. Introduce el token completo cuando se solicite; el siguiente bloque no lo muestra en pantalla ni lo escribe literalmente en el historial de comandos:

```powershell
# Formato ilustrativo, no válido: 1234567890:TOKEN_FICTICIO_NO_VALIDO
$TokenSeguro = Read-Host "Introduce el token del bot" -AsSecureString
$BotToken = [System.Net.NetworkCredential]::new("", $TokenSeguro).Password
$BaseURL = "https://api.telegram.org/bot$BotToken"

$Bot = Invoke-RestMethod -Uri "$BaseURL/getMe" -Method Get -ErrorAction Stop
$Bot | Select-Object ok
$Bot.result | Format-Table id, first_name, username
```

`ok` debe ser `True` y `result.username` debe coincidir con el bot añadido al grupo. Una respuesta `401 Unauthorized` indica que debes revisar o renovar el token; un `404 Not Found` también puede indicar un token incompleto o una URL mal formada. El `id` devuelto por `getMe` identifica al bot, **no al grupo**.

Consulta las actualizaciones recibidas por el bot mediante `getUpdates`. El bloque incluye mensajes y cambios de pertenencia del bot al grupo:

```powershell
$Response = Invoke-RestMethod -Uri "$BaseURL/getUpdates" `
    -Method Post `
    -Body @{
        timeout = 5
        allowed_updates = '["message","my_chat_member"]'
    } `
    -ErrorAction Stop

$Response | Select-Object ok
$Chats = @($Response.result | ForEach-Object {
    if ($_.message) { $_.message.chat }
    elseif ($_.my_chat_member) { $_.my_chat_member.chat }
} | Where-Object {
    $_.type -in @("group", "supergroup")
} | Sort-Object id -Unique)

$Chats | Format-Table id, title, type
```

Identifica la fila del grupo `Fintech - SRE y SecOps` y copia su campo `id`, incluido el signo negativo y todos sus dígitos. Por ejemplo, `-1234567890` para un grupo o `-1001234567890` para un supergrupo son valores ficticios: utiliza siempre el valor exacto devuelto por la API, sin convertirlo a un entero de 32 bits ni agregar o quitar prefijos.

**Si `getUpdates` devuelve `ok: True` y `result: []`, o no aparece el grupo:**

1. Confirma con `getMe` que consultas el bot correcto y revisa que siga siendo miembro del grupo.
2. Envía nuevamente `/start@NombreDelBot` desde tu cuenta, dentro del grupo y después de ejecutar la consulta anterior; usa el username real obtenido con `getMe`. Repite el bloque de `getUpdates`. Un mensaje de texto sin mencionar al bot puede no llegar con el modo de privacidad activado; no es necesario desactivarlo.
3. Detén otros programas que estén consumiendo `getUpdates` con ese mismo bot y vuelve a enviar el comando. La API devuelve actualizaciones pendientes, no el historial completo del grupo, y las conserva como máximo 24 horas.
4. Si el bot se reutilizó y la consulta presenta un conflicto por un webhook activo, compruébalo en la misma sesión:

```powershell
$Webhook = Invoke-RestMethod -Uri "$BaseURL/getWebhookInfo" -ErrorAction Stop
$WebhookActivo = -not [string]::IsNullOrWhiteSpace($Webhook.result.url)
[PSCustomObject]@{
    WebhookActivo = $WebhookActivo
    ActualizacionesPendientes = $Webhook.result.pending_update_count
} | Format-List
```

Un webhook activo impide usar `getUpdates`. Solo si el bot es exclusivo de este laboratorio, ejecuta el siguiente bloque para retirarlo sin descartar actualizaciones pendientes. Si pertenece a otra integración, crea un bot independiente con BotFather.

```powershell
if ($WebhookActivo) {
    Invoke-RestMethod -Uri "$BaseURL/deleteWebhook" `
        -Method Post `
        -Body @{ drop_pending_updates = "false" } `
        -ErrorAction Stop | Select-Object ok, result
}
```

Después, envía de nuevo el comando dirigido al bot y repite `getUpdates`. La integración de Telegram de Grafana envía mensajes mediante la API y no requiere configurar un webhook. Consulta las [preguntas frecuentes sobre bots de Telegram](https://core.telegram.org/bots/faq#what-messages-will-my-bot-get) para el comportamiento del modo de privacidad y la recepción de actualizaciones.

**Alternativa desde Telegram Web:** abre el grupo en [Telegram Web A](https://web.telegram.org/a/) y revisa la barra de direcciones. Si aparece una URL como `https://web.telegram.org/a/#-1234567890` (ejemplo ficticio), copia el número posterior a `#`, con su signo y todos sus dígitos. El formato puede variar entre clientes; considera ese número un candidato y verifícalo mediante `getChat` y `sendMessage`, como se indica a continuación. Si no coincide con el grupo, utiliza el `message.chat.id` devuelto por `getUpdates`.

#### 12.3. Verificar el envío de mensajes

En la misma sesión de PowerShell, introduce el Chat ID obtenido y confirma mediante `getChat` que corresponde al grupo previsto. Conserva el identificador como cadena de texto:

```powershell
$ChatId = Read-Host "Introduce el Chat ID completo (ejemplo ficticio: -1234567890)"

$Chat = Invoke-RestMethod -Uri "$BaseURL/getChat" `
    -Method Post `
    -Body @{ chat_id = $ChatId } `
    -ErrorAction Stop

$Chat | Select-Object ok
$Chat.result | Format-Table id, title, type
```

Comprueba `ok: True`, el título `Fintech - SRE y SecOps` y el tipo `group` o `supergroup` antes de enviar la prueba:

```powershell
$Prueba = Invoke-RestMethod -Uri "$BaseURL/sendMessage" `
    -Method Post `
    -Body @{
        chat_id = $ChatId
        text = "Prueba exitosa - Sistema Distribuido AWS + Grafana + Telegram"
    } `
    -ErrorAction Stop

$Prueba | Select-Object ok
$Prueba.result.chat | Format-Table id, title, type

Remove-Variable TokenSeguro,BotToken,BaseURL -ErrorAction SilentlyContinue
```

Si `ok` es `True` y el mensaje aparece en el grupo correcto, el token, el Chat ID y el permiso de envío están verificados. Ante `400 Bad Request: chat not found`, revisa el identificador completo y que el bot pertenezca al grupo; ante `403 Forbidden`, comprueba que no haya sido expulsado o restringido. Esta prueba confirma la comunicación con Telegram desde el equipo administrador; la prueba del contacto en Grafana comprobará el envío desde EC2. No compartas errores que incluyan la URL completa con el token.

Consulta la documentación de la [API de bots de Telegram](https://core.telegram.org/bots/api) para más detalles sobre `getMe`, `getUpdates`, `getWebhookInfo`, `deleteWebhook`, `getChat` y `sendMessage`.

#### 12.4. Configurar el punto de contacto y la plantilla en Grafana

1. Accede a Grafana en `http://127.0.0.1:3000`, mediante el túnel SSH de la [sección 14](#14-despliegue-en-aws-ec2) si trabajas en EC2. En **Alerting → Notification configuration → Contact points**, selecciona **New contact point** o **Add contact point**, según la interfaz.
2. Introduce `Telegram - Fintech` como nombre y selecciona **Telegram** como integración.
3. Introduce el token vigente en **BOT API Token** y el identificador verificado del grupo en **Chat ID**. Deja la URL de la API predeterminada y el campo **Message Thread ID** vacío para un grupo sin temas específicos.
4. En **Notification settings**, deja desactivada la opción **Disable resolved message** para recibir las notificaciones de recuperación. Usa **Test → Send test notification**, comprueba que el mensaje llegue al grupo y guarda el contacto con **Save contact point**.
5. En la pestaña **Templates** (Notification templates), crea un grupo, por ejemplo `fintech-telegram`, pega la plantilla existente que se muestra a continuación y guarda el grupo. El nombre que invoca el mensaje es `fintech.telegram.message`:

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

Vuelve a editar **Telegram - Fintech**. En **Optional settings**, elige **Parse Mode: None** para enviar texto sin interpretación de HTML o Markdown. En **Message** (o **Edit Message → Enter custom message**), escribe únicamente:

```gotemplate
{{ template "fintech.telegram.message" . }}
```

Comprueba nuevamente que **Disable resolved message** permanezca desactivado. Guarda y verifica el contacto con **Test → Send test notification**; la alerta de prueba puede mostrar `N/D` porque no contiene todas las etiquetas y anotaciones de las reglas reales.

La [guía oficial de Telegram para Grafana](https://grafana.com/docs/grafana/latest/alerting/configure-notifications/manage-contact-points/integrations/configure-telegram/) describe la creación y prueba del contacto. Si la prueba desde PowerShell funciona y la de Grafana falla, revisa el token y el Chat ID guardados, la plantilla y el acceso HTTPS saliente desde EC2 a `api.telegram.org`.

#### 12.5. Configurar la política de notificaciones

1. Abre **Alerting → Notification configuration → Notification policies** y utiliza el Alertmanager de Grafana si aparece un selector.
2. Dentro de **Default policy**, selecciona **Add route** para agregar una ruta hija al árbol existente. En interfaces que utilicen otra denominación, la acción equivalente es **New child policy**. No crees un nuevo árbol con **New notification policy**.
3. Agrega ambos matchers con el operador de igualdad `=` y selecciona **Telegram - Fintech** como **Contact point**. Los dos matchers deben cumplirse en la misma alerta.
4. Activa **Override grouping** y **Override general timings** y configura exactamente estos valores:

| Opción | Valor |
| --- | --- |
| Contact point | `Telegram - Fintech` |
| Matcher de proyecto | `project = fintech` |
| Matcher de severidad | `severity = critical` |
| Group by | `alertname`, `service` |
| Group wait | `5s` |
| Group interval | `30s` |
| Repeat interval | `5m` |

Guarda la ruta con **Save policy** y comprueba que aparezca como hija de **Default policy**. Revisa que ninguna política hermana anterior capture los incidentes antes de esta ruta y que no haya silencios ni intervalos de desactivación que impidan las pruebas. La [documentación de políticas de Grafana](https://grafana.com/docs/grafana/latest/alerting/configure-notifications/create-notification-policy/) explica el enrutamiento y la herencia de opciones.

#### 12.6. Comprobar las notificaciones FIRING y RESOLVED

1. Confirma que los targets de Prometheus estén `UP` y que las reglas se evalúen en **Alerting → Alert rules → Fintech → fintech-incidentes**.
2. Ejecuta el simulador en el entorno donde corre el laboratorio, mediante el comando correspondiente de la [sección 13](#13-simulador-automatizado), y selecciona la opción `5` para la demostración completa. También puedes ejecutar por separado las opciones `2` (seguridad) y `3` (operativo), esperando la recuperación de cada incidente.
3. Durante cada ráfaga, comprueba en Grafana la transición de la instancia a **Firing** y en Telegram el mensaje **FIRING**, con el nombre de la alerta, la severidad `critical`, el servicio `api-transacciones`, la descripción, el valor y el umbral definidos en la plantilla.
4. Al finalizar la ráfaga, conserva los servicios y la recolección activos. Cuando los errores salgan de la ventana de un minuto y el valor vuelva al umbral o por debajo, verifica la recuperación en Grafana y la recepción de **RESOLVED** para la misma alerta y servicio. Considera la evaluación cada `10s` y los tiempos de agrupación de la política; el cierre no se notifica necesariamente de inmediato.

El botón **Test** comprueba el destino y la plantilla, pero no valida los matchers ni la evaluación de las reglas. Si llega **FIRING** y falta **RESOLVED**, comprueba la recuperación real, espera el intervalo de agrupación y revisa que **Disable resolved message** siga desactivado. En cada instalación, local o en EC2, el contacto, la plantilla y la política se configuran manualmente en Grafana.

## 13. Simulador automatizado

Desde la raíz en Windows, con Python 3.11 y Docker Compose en marcha:

```powershell
py -3.11 scripts/simular_incidentes.py
```

En Ubuntu con Python 3.11 instalado puedes usar `python3.11 scripts/simular_incidentes.py`. En EC2, desde la sesión SSH y la raíz del repositorio, reutiliza la imagen de Identidad:

```bash
sudo docker run --rm -it \
  --network host \
  --mount "type=bind,source=$PWD/scripts,target=/scripts,readonly" \
  --entrypoint python \
  fintech-identidad:db \
  /scripts/simular_incidentes.py
```

El comando usa la red de la instancia para acceder a sus puertos `127.0.0.1` y crea un contenedor temporal que existe solo mientras se ejecuta el simulador.

| Opción | Escenario |
| --- | --- |
| `1` | Flujo normal: login, verificación y pago de USD 50.00 (`200`). |
| `2` | Seguridad: 15 pagos rechazados (`401`) con un JWT de firma alterada y una comprobación adicional de permisos (`403`). |
| `3` | Operativo: ocho respuestas `500` simuladas con una cuenta `admin` verificada. |
| `4` | Latencia: una petición inicial, una espera de 10 s y cinco peticiones secuenciales separadas por 2 s. Muestra el promedio medido por el cliente, distinto del p95. |
| `5` | Demostración completa en ese orden. Se detiene con un resumen parcial si falla un escenario obligatorio o su recuperación. |
| `0` | Salir; `Ctrl+C` permite interrumpir la ejecución. |

Los nombres de cuenta propuestos son `cliente` y `admin`. Las contraseñas se piden sin eco y permanecen en memoria. **Cada pago válido, incluidos los pagos posteriores a los incidentes, queda registrado como dato de laboratorio.** El simulador no reintenta automáticamente un pago si se pierde su respuesta.

Antes de las ráfagas, el simulador comprueba los dos `/health`, que ambas series `up` sean `1`, que el scrape no tenga más de 15 s, que existan al menos 10 scrapes exitosos por target en el último minuto y que la métrica parta de cero. Usa las consultas de las reglas y selecciona `api-transacciones`. Consulta cada 5 s: hasta 45 s para observar un valor estrictamente superior al umbral y hasta 120 s para confirmar un cero real en la recuperación. Un valor ausente o no finito no cuenta como cero. El script comprueba las métricas; verifica **FIRING** y **RESOLVED** de ambos incidentes en el chat de Telegram.

## 14. Despliegue en AWS EC2

### Preparar la instancia

1. Selecciona Ubuntu Server en una instancia **x86_64** con recursos suficientes; se recomiendan **4 GB de RAM** para el laboratorio.
2. En el **Security Group**, permite entrada **TCP 22** solo desde la IP pública del administrador (por ejemplo, `IP_PUBLICA_ADMIN/32`). No abras `3000`, `5000`, `5001`, `5432` ni `9090`. Permite la salida necesaria para resolución DNS, descargas por HTTPS (`443`), repositorios Ubuntu que usen HTTP (`80`), GitHub por SSH (`22`) y Telegram por HTTPS.
3. Guarda el archivo privado `.pem` fuera del repositorio. En Linux aplica `chmod 600 "RUTA_CLAVE.pem"`; en Windows limita los permisos de lectura a tu cuenta. Abre una sesión como `ubuntu`:

```console
ssh -i "RUTA_CLAVE.pem" ubuntu@IP_PUBLICA_EC2
```

### Instalar Docker desde el repositorio APT oficial

En la sesión SSH de Ubuntu:

```bash
sudo apt-get update
sudo apt-get install -y ca-certificates curl git openssl
sudo install -m 0755 -d /etc/apt/keyrings
sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
sudo chmod a+r /etc/apt/keyrings/docker.asc

. /etc/os-release
sudo tee /etc/apt/sources.list.d/docker.sources >/dev/null <<EOF
Types: deb
URIs: https://download.docker.com/linux/ubuntu
Suites: ${UBUNTU_CODENAME:-$VERSION_CODENAME}
Components: stable
Architectures: $(dpkg --print-architecture)
Signed-By: /etc/apt/keyrings/docker.asc
EOF

sudo apt-get update
sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
sudo systemctl enable --now docker
sudo docker compose version
```

### Clonar y configurar

Genera en EC2 una clave distinta de la `.pem` de acceso:

```bash
ssh-keygen -t ed25519 -f "$HOME/.ssh/fintech_github" -C "fintech-ec2"
cat "$HOME/.ssh/fintech_github.pub"
```

Agrega solo la clave **pública** en **GitHub → Settings → Deploy keys → Add deploy key**, dejando **Allow write access** desmarcado. Si protegiste la clave con una frase de paso, inicia el agente con `eval "$(ssh-agent -s)"` y cárgala con `ssh-add "$HOME/.ssh/fintech_github"`. Comprueba la [huella SSH publicada por GitHub](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/githubs-ssh-key-fingerprints) antes de aceptar un host nuevo.

Instala desde `main`, que contendrá la versión de entrega **después del merge**. Sustituye `ORGANIZACION/REPOSITORIO` por la ruta del proyecto:

```bash
GIT_SSH_COMMAND="ssh -i \"$HOME/.ssh/fintech_github\" -o IdentitiesOnly=yes" \
  git clone --branch main git@github.com:ORGANIZACION/REPOSITORIO.git fintech
cd fintech
```

Para una instalación nueva, genera `.env` a partir de `.env.example`. Cada llamada a `openssl` produce un secreto distinto. El bloque no imprime los valores y se niega a sobrescribir un `.env` existente:

```bash
(
  set -eu
  set -o noclobber
  umask 077
  exec 3> .env || exit 1
  while IFS= read -r linea || [ -n "$linea" ]; do
    linea=${linea%$'\r'}
    variable=${linea%%=*}
    case "$variable" in
      JWT_SECRET|POSTGRES_PASSWORD|IDENTIDAD_DB_PASSWORD|TRANSACCIONES_DB_PASSWORD|TEST_ADMIN_PASSWORD|TEST_CLIENTE_PASSWORD|GF_SECURITY_ADMIN_PASSWORD)
        secreto="$(openssl rand -hex 32)"
        printf '%s=%s\n' "$variable" "$secreto"
        ;;
      *) printf '%s\n' "$linea" ;;
    esac
  done < .env.example >&3
  chmod 600 .env
)
```

Valida, descarga las imágenes base de los servicios externos, construye los microservicios e inicia los cinco contenedores:

```bash
sudo docker compose config --quiet
sudo docker compose pull postgres prometheus grafana
sudo docker compose build
sudo docker compose up -d --wait --wait-timeout 180
sudo docker compose ps
```

Aplica la configuración manual de Telegram en esta instancia y ejecuta la opción `5` del simulador cuando los targets estén `UP` y exista un minuto de muestras.

### Acceso remoto con túneles SSH

Ejecuta este comando en **PowerShell de Windows** o en una **terminal de Linux** en el equipo administrador. Mantén abierta la sesión:

```console
ssh -i "RUTA_CLAVE.pem" -N -o ExitOnForwardFailure=yes -o ServerAliveInterval=30 -L 127.0.0.1:3000:127.0.0.1:3000 -L 127.0.0.1:9090:127.0.0.1:9090 ubuntu@IP_PUBLICA_EC2
```

Abre `http://127.0.0.1:3000` para Grafana y `http://127.0.0.1:9090` para Prometheus. Si los puertos locales están ocupados, cambia solo el puerto local de cada `-L`: `127.0.0.1:13000:127.0.0.1:3000` y `127.0.0.1:19090:127.0.0.1:9090`. En ese caso usa `http://127.0.0.1:13000` y `http://127.0.0.1:19090`. El Security Group y los puertos remotos quedan iguales.

## 15. Pruebas unitarias y de integración

El repositorio define **113 métodos de prueba**: **41** de Identidad, **46** de Transacciones y **26** del simulador. Este recuento describe las pruebas definidas. Los comandos ejecutan casos con datos ficticios, sin red ni credenciales reales.

### Unitarias en Windows (PowerShell)

Con las imágenes de los microservicios construidas, desde la raíz:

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

py -3.11 -m unittest discover -s scripts -p test_simulador.py -v
```

La última prueba usa Python local y mocks, sin conectarse a los servicios.

### Unitarias en Ubuntu o EC2 (Bash)

```bash
sudo docker run --rm --network none \
  --mount "type=bind,source=$PWD/servicio-identidad/test_auth.py,target=/app/test_auth.py,readonly" \
  --mount "type=bind,source=$PWD/servicio-identidad/test_database.py,target=/app/test_database.py,readonly" \
  --mount "type=bind,source=$PWD/servicio-identidad/test_metrics.py,target=/app/test_metrics.py,readonly" \
  fintech-identidad:db python -m unittest -v test_auth test_database test_metrics

sudo docker run --rm --network none \
  --mount "type=bind,source=$PWD/api-transacciones/test_api.py,target=/app/test_api.py,readonly" \
  --mount "type=bind,source=$PWD/api-transacciones/test_database.py,target=/app/test_database.py,readonly" \
  --mount "type=bind,source=$PWD/api-transacciones/test_metrics.py,target=/app/test_metrics.py,readonly" \
  fintech-transacciones:db python -m unittest -v test_api test_database test_metrics

sudo docker run --rm \
  --network none \
  --mount "type=bind,source=$PWD/scripts,target=/scripts,readonly" \
  --entrypoint python \
  fintech-identidad:db \
  -m unittest discover -s /scripts -p test_simulador.py -v
```

### Integración en el laboratorio

1. Confirma los dos `/health` y los targets `UP`. Ejecuta la opción `1` del simulador y copia el **UUID** que muestra. El flujo autentica al cliente, verifica el JWT y registra un pago.
2. Consulta los usuarios, los permisos de conexión y el pago de prueba. En PowerShell, quita `sudo` y une las líneas separadas por `\` (sin la barra). Sustituye `UUID_DEL_PAGO` por el UUID obtenido:

```bash
sudo docker compose exec -T postgres psql -X -U postgres -d identidad_db \
  -c 'SELECT id, username, role FROM usuarios ORDER BY username;'

sudo docker compose exec -T postgres psql -X -U postgres -d postgres -c "
SELECT rolname,
       has_database_privilege(rolname, 'identidad_db', 'CONNECT') AS identidad,
       has_database_privilege(rolname, 'transacciones_db', 'CONNECT') AS transacciones
FROM pg_roles WHERE rolname IN ('identidad_app', 'transacciones_app') ORDER BY rolname;"

sudo docker compose exec -T postgres psql -X -U postgres -d transacciones_db \
  -c "SELECT id, usuario, monto, moneda, fecha FROM transacciones WHERE id = 'UUID_DEL_PAGO'::uuid;"
```

   Se espera que `identidad_app` solo tenga `CONNECT` a Identidad y `transacciones_app` solo a Transacciones. Para verificar persistencia durante una ventana de mantenimiento del laboratorio, detén y reanuda Compose como se indica abajo; repite las consultas y comprueba que no se duplicaron usuarios y que persiste el mismo UUID.
3. Para verificar incidentes y notificaciones, configura el contacto y la política, ejecuta la opción `5` y contrasta en Grafana y Telegram los estados **FIRING** y **RESOLVED** de cada incidente. El botón **Test** del contacto no comprueba ese enrutamiento.

## 16. Seguridad

- Las contraseñas de las cuentas de prueba se guardan como hashes. Los JWT están firmados, tienen expiración y se validan antes de aplicar los permisos por rol.
- El SQL está parametrizado y los roles de PostgreSQL están restringidos a sus bases y tablas. Los datos se almacenan en volúmenes persistentes.
- Los puertos publicados están vinculados a localhost y PostgreSQL no publica puertos. El Security Group permite solo SSH desde la IP autorizada; Grafana exige autenticación, sin acceso anónimo ni registro público.
- Conserva `.env` con permisos `600` en Ubuntu y las claves privadas fuera del repositorio. No compartas contraseñas, JWT, tokens de Telegram ni Chat IDs en capturas, exportaciones o Git.
- La Deploy Key de GitHub es independiente de la clave de acceso EC2 y tiene permiso de **solo lectura**. Restringe el acceso a respaldos y evidencias locales.

## 17. Administración, detención y recuperación del sistema

Desde la raíz del mismo proyecto en EC2, usa `stop` para conservar los contenedores y volúmenes. Para reanudar:

```bash
sudo docker compose stop
sudo docker compose up -d --wait
sudo docker compose ps
```

**`docker compose down -v` elimina los volúmenes y sus datos.** Conserva el nombre del proyecto de Compose y la configuración con la que se inicializaron sus volúmenes. Usa `sudo docker compose logs --tail=80` para diagnosticar el arranque y verifica `/health` y los targets después de reanudar.

Al detener y volver a iniciar EC2, la IP pública puede cambiar. Actualiza el destino de SSH y de los túneles si corresponde. Ejecuta de nuevo **`sudo docker compose up -d --wait`** después de iniciar la instancia: no todos los servicios tienen una política explícita de reinicio. El almacenamiento **EBS puede seguir generando cargos** aunque la instancia esté detenida.

Para aplicar cambios de aprovisionamiento recreando solo Grafana, usa `sudo docker compose up -d --no-deps --force-recreate grafana`. Si PostgreSQL ya está saludable, puedes reconstruir únicamente los microservicios con `sudo docker compose build servicio-identidad api-transacciones` y aplicar las imágenes con `sudo docker compose up -d --no-deps --wait servicio-identidad api-transacciones`.

Validación opcional de Prometheus desde PowerShell, sin levantar el servicio:

```powershell
$promConfig = (Resolve-Path ./prometheus/prometheus.yml).Path
docker run --rm --network none --tmpfs /prometheus --entrypoint /bin/promtool `
    --mount "type=bind,source=$promConfig,target=/etc/prometheus/prometheus.yml,readonly" `
    prom/prometheus:v3.17.0 check config /etc/prometheus/prometheus.yml
```

## 18. Alcance y limitaciones

El sistema es un laboratorio académico con pagos simulados, no una plataforma financiera productiva. Utiliza una sola instancia EC2, un servidor PostgreSQL y un worker por microservicio. No ofrece alta disponibilidad, balanceo de carga, revocación inmediata de JWT, refresh tokens ni registro público de usuarios. La ruta de latencia ocupa el único worker de Transacciones mientras dura la espera.
