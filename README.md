# Sistema Distribuido con Identidad JWT y Alertas Automáticas de Incidentes en AWS

Proyecto académico que simula una fintech con dos microservicios independientes. En la **etapa 4**, ambos exponen métricas HTTP en `/metrics`, y PostgreSQL conserva los usuarios y pagos simulados. La recolección con Prometheus, la visualización y las alertas con Grafana y Telegram, y el despliegue en AWS siguen pendientes.

## Tecnologías seleccionadas

- **Python 3.11, Flask y Gunicorn** para ambos microservicios, con un worker por servicio.
- **PyJWT con HS256** para la firma y validación de tokens y **Werkzeug** para los hashes de contraseñas.
- **PostgreSQL 16 y Psycopg 3** para almacenar los datos con consultas parametrizadas.
- **`prometheus-client`** para instrumentar y exponer métricas HTTP en ambos microservicios.
- **Prometheus** para recolectar métricas HTTP y **Grafana OSS** para visualizarlas y evaluar reglas de alerta. Las notificaciones se enviarán por la integración nativa de Grafana con **Telegram**.
- **Docker y Docker Compose** para ejecutar el sistema. El destino final será **Amazon EC2 con Ubuntu Server**.
- **Git y GitHub** para el control de versiones.

## Arquitectura de la etapa 4

1. **Servicio de Identidad** (`127.0.0.1:5000`): consulta `identidad_db` para autenticar usuarios y verificar que el usuario y el rol de un JWT coincidan con los datos persistentes.
2. **API de Transacciones** (`127.0.0.1:5001`): valida el JWT localmente con los nombres y roles configurados, y confirma los pagos simulados en `transacciones_db` antes de responder.
3. **PostgreSQL** (`postgres:5432`): un único contenedor con dos bases independientes. Ambos microservicios se conectan por la red privada de Compose. El puerto de PostgreSQL no se publica en el host.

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
├── docker-compose.yml     # PostgreSQL y los dos microservicios
├── README.md
├── postgres/init.sql      # Roles, bases, tablas y permisos
├── servicio-identidad/    # Servicio de autenticación y JWT implementado
├── api-transacciones/     # API protegida de transacciones simuladas
├── prometheus/            # Configuración futura de recolección de métricas
├── grafana/
│   ├── provisioning/      # Configuración futura de aprovisionamiento
│   └── dashboards/        # Tableros de observabilidad
└── scripts/               # Scripts de simulación de incidentes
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
| `http_request_duration_seconds` | Histogram | Mide la latencia en segundos. Sus buckets permitirán calcular el percentil 95 con `histogram_quantile()`. |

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

Compose proporciona `DB_HOST=postgres`, `DB_PORT=5432` y el `DB_NAME`, `DB_USER` y `DB_PASSWORD` propios de cada microservicio. Las variables de Grafana de la plantilla no intervienen en esta etapa.

Desde la raíz del repositorio:

```powershell
docker compose config --quiet
docker compose up --build --wait
docker compose ps
```

Compose espera el healthcheck de PostgreSQL antes de arrancar los microservicios. Si los puertos locales `5000` o `5001` están ocupados, identifica primero qué contenedores los usan.

El volumen nombrado `postgres_data` conserva las bases, los roles y las tablas entre reinicios o recreaciones. La imagen oficial ejecuta `postgres/init.sql` **solo al inicializar un volumen vacío**. Editar SQL o las contraseñas de PostgreSQL en `.env` no actualiza un volumen inicializado. Si la primera inicialización falla y el volumen queda incompleto, inspecciona el volumen antes de volver a iniciar. **`docker compose down -v` elimina el volumen y sus datos.**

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
