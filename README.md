# Sistema Distribuido con Identidad JWT y Alertas Automáticas de Incidentes en AWS

Proyecto académico que simula una fintech con dos microservicios independientes. En la **etapa 3** están implementados el Servicio de Identidad y la API de Transacciones. La instrumentación de métricas, las alertas y el despliegue en AWS siguen pendientes.

## Tecnologías seleccionadas

- **Python 3.11 y Flask** para ambos microservicios.
- **PyJWT con HS256** para la firma y validación de tokens. Los usuarios de prueba se mantienen en memoria, sin base de datos.
- **Prometheus** para recolectar métricas HTTP y **Grafana OSS** para visualizarlas y evaluar reglas de alerta. Las notificaciones se enviarán por la integración nativa de Grafana con **Telegram**.
- **Docker y Docker Compose** para ejecutar el sistema. El destino final será **Amazon EC2 con Ubuntu Server**.
- **Git y GitHub** para el control de versiones.

## Arquitectura prevista

1. El cliente se autentica en el Servicio de Identidad y recibe un JWT firmado con HS256.
2. El cliente presenta el JWT a la API de Transacciones, que lo valida localmente y comprueba el rol antes de procesar una operación simulada.
3. Prometheus recolectará métricas HTTP de ambos servicios. Grafana consultará esas métricas para mostrar un tablero y enviar a Telegram alertas operativas y de seguridad.

## Estructura del repositorio

```text
.
├── .env.example           # Variables de entorno con valores ficticios
├── .gitignore             # Exclusiones de Git para secretos y archivos locales
├── README.md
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

El servicio utiliza Python 3.11, Flask, PyJWT y Werkzeug. Al arrancar, crea dos cuentas en memoria (`admin` y `cliente`) y guarda únicamente los hashes de sus contraseñas. El rol de cada cuenta lo asigna el servicio. Gunicorn ejecuta la aplicación con un worker y un usuario sin privilegios de root dentro del contenedor.

### Endpoints

| Método y ruta | Entrada | Respuesta |
| --- | --- | --- |
| `POST /auth/login` | JSON con `username` y `password` | `200` con `access_token`, `token_type` (`Bearer`) y `expires_in` en segundos. `400` ante datos inválidos; `401` ante credenciales incorrectas. |
| `GET /auth/verify` | `Authorization: Bearer <token>` | `200` con `valid`, `username`, `role` y `exp` (segundos Unix en UTC). `401` con `WWW-Authenticate: Bearer` si el token falta o es inválido. |
| `GET /health` | Sin autenticación | `200` con `{"status":"UP","service":"servicio-identidad"}`. |

Los JWT se emiten con `iss=servicio-identidad` y `aud=api-transacciones`. La verificación comprueba la firma, el algoritmo, los claims obligatorios y que el usuario y el rol coincidan con una de las cuentas configuradas.

### Variables de entorno

Configura manualmente un `.env` local en la raíz, usando `.env.example` como referencia. Usa una clave aleatoria y reemplaza las contraseñas ficticias antes de arrancar: el servicio rechaza los valores de ejemplo y las variables obligatorias ausentes o vacías.

| Variable | Valor esperado |
| --- | --- |
| `JWT_SECRET` | Clave de firma de al menos 32 bytes en UTF-8. |
| `JWT_ALGORITHM` | `HS256`. Es el único algoritmo permitido. |
| `JWT_EXPIRATION_MINUTES` | Entero positivo. La plantilla propone `15` (900 segundos). |
| `TEST_ADMIN_USERNAME`, `TEST_ADMIN_PASSWORD` | Nombre y contraseña de la cuenta con rol `admin`. |
| `TEST_CLIENTE_USERNAME`, `TEST_CLIENTE_PASSWORD` | Nombre y contraseña de la cuenta con rol `cliente`. El nombre debe ser distinto al del administrador. |

### Construir y ejecutar con Docker

Desde la raíz del repositorio:

```powershell
docker build -t servicio-identidad:etapa2 ./servicio-identidad
docker run --rm --env-file .env -p 127.0.0.1:5000:5000 servicio-identidad:etapa2
```

En otra terminal de PowerShell, consulta el estado, inicia sesión con una de las cuentas configuradas y verifica el token sin imprimirlo:

```powershell
$base = 'http://127.0.0.1:5000'
Invoke-RestMethod "$base/health"

$cuenta = Get-Credential -Message 'Ingresa una cuenta de prueba del Servicio de Identidad'
$login = Invoke-RestMethod -Method Post -Uri "$base/auth/login" -ContentType 'application/json' -Body (@{
    username = $cuenta.UserName
    password = $cuenta.GetNetworkCredential().Password
} | ConvertTo-Json)
Invoke-RestMethod "$base/auth/verify" -Headers @{ Authorization = "Bearer $($login.access_token)" }
```

### Ejecutar las pruebas

Con la imagen construida, ejecuta `unittest` desde la raíz en PowerShell. Se monta únicamente el archivo de pruebas en modo de solo lectura. Las pruebas usan credenciales ficticias propias y no requieren `.env`.

```powershell
$test = (Resolve-Path ./servicio-identidad/test_auth.py).Path
docker run --rm --mount "type=bind,source=$test,target=/app/test_auth.py,readonly" servicio-identidad:etapa2 python -m unittest -v test_auth
```

## API de Transacciones

La API valida localmente los JWT emitidos por el Servicio de Identidad. Comprueba la firma HS256, los claims obligatorios (`sub`, `role`, `iss`, `aud`, `iat` y `exp`) y la correspondencia entre el usuario y su rol. No necesita acceso a las contraseñas ni hace peticiones al Servicio de Identidad. Los pagos son simulados y no se guardan.

### Endpoints y permisos

| Método y ruta | Sin JWT válido | `cliente` | `admin` | Comportamiento |
| --- | --- | --- | --- | --- |
| `POST /api/pagos` | `401` | `200` o `400` | `200` o `400` | Recibe `{"monto":50.00,"moneda":"USD"}`. Un pago válido devuelve `mensaje`, `id_transaccion` (UUID), `monto`, `moneda`, `usuario` del JWT y `fecha` en UTC. |
| `GET /api/error` | `401` | `403` | `500` | Simula un fallo de conexión con la pasarela de pagos sin detener el servicio. |
| `GET /api/lento` | `401` | `200` | `200` | Simula una respuesta lenta con un retraso de 3 segundos. Durante la espera, el único worker no atiende otras peticiones. |
| `GET /health` | `200` | `200` | `200` | Devuelve `{"status":"UP","service":"api-transacciones"}` sin requerir autenticación. |

Los endpoints protegidos usan `Authorization: Bearer <token>`. Las respuestas `401` incluyen `WWW-Authenticate: Bearer`; `403` indica que el JWT es válido pero el rol no tiene permiso. Para pagos, un `400` indica que el cuerpo no es un objeto JSON, el monto no es un número finito mayor que cero o la moneda no es `USD`.

### Variables de entorno de la API

Crea manualmente un archivo local `.env.transacciones` en la raíz. Git ignora ese nombre. Incluye solo estas cuatro variables y usa los mismos valores que en el Servicio de Identidad:

| Variable | Valor esperado |
| --- | --- |
| `JWT_SECRET` | La misma clave de firma, de al menos 32 bytes en UTF-8. |
| `JWT_ALGORITHM` | `HS256`. |
| `TEST_ADMIN_USERNAME` | Nombre de la cuenta con rol `admin`. |
| `TEST_CLIENTE_USERNAME` | Nombre de la cuenta con rol `cliente`, distinto del administrador. |

No copies las contraseñas ni `JWT_EXPIRATION_MINUTES` a este archivo. La API usa la expiración que ya viene en el JWT.

### Construir y ejecutar con Docker

Desde la raíz del repositorio:

```powershell
docker build -t api-transacciones:etapa3 ./api-transacciones
docker run --rm --env-file .env.transacciones -p 127.0.0.1:5001:5001 api-transacciones:etapa3
```

### Probar ambos servicios juntos

Con Identidad en `127.0.0.1:5000` y Transacciones en `127.0.0.1:5001`, usa una de las cuentas configuradas. El ejemplo obtiene un JWT de Identidad y lo envía directamente a la API sin imprimirlo:

```powershell
$identidad = 'http://127.0.0.1:5000'
$transacciones = 'http://127.0.0.1:5001'
Invoke-RestMethod "$transacciones/health"

$cuenta = Get-Credential -Message 'Ingresa una cuenta del Servicio de Identidad'
$loginBody = @{
    username = $cuenta.UserName
    password = $cuenta.GetNetworkCredential().Password
} | ConvertTo-Json
$login = Invoke-RestMethod -Method Post -Uri "$identidad/auth/login" `
    -ContentType 'application/json' -Body $loginBody
$authHeaders = @{ Authorization = "Bearer $($login.access_token)" }

Invoke-RestMethod -Method Post -Uri "$transacciones/api/pagos" `
    -Headers $authHeaders -ContentType 'application/json' -Body '{"monto":50.00,"moneda":"USD"}'
Invoke-RestMethod "$transacciones/api/lento" -Headers $authHeaders
```

### Ejecutar las pruebas de la API

Con la imagen construida, ejecuta desde la raíz en PowerShell. `unittest` monta `test_api.py` en modo de solo lectura y usa datos ficticios, sin archivos de entorno:

```powershell
$test = (Resolve-Path ./api-transacciones/test_api.py).Path
docker run --rm --mount "type=bind,source=$test,target=/app/test_api.py,readonly" api-transacciones:etapa3 python -m unittest -v test_api
```
