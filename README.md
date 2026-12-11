# Sistema Distribuido con Identidad JWT y Alertas Automáticas de Incidentes en AWS

Proyecto académico que simulará una fintech con dos microservicios independientes. En la **etapa 2** está implementado el Servicio de Identidad, que puede ejecutarse de forma independiente. La API de transacciones, la observabilidad y el despliegue en AWS siguen pendientes.

## Tecnologías seleccionadas

- **Python 3.11 y Flask** para ambos microservicios.
- **PyJWT con HS256** para la firma y validación de tokens. Los usuarios de prueba se mantendrán en memoria, sin base de datos.
- **Prometheus** para recolectar métricas HTTP y **Grafana OSS** para visualizarlas y evaluar reglas de alerta. Las notificaciones se enviarán por la integración nativa de Grafana con **Telegram**.
- **Docker y Docker Compose** para ejecutar el sistema. El destino final será **Amazon EC2 con Ubuntu Server**.
- **Git y GitHub** para el control de versiones.

## Arquitectura prevista

1. El cliente se autentica en el Servicio de Identidad y recibe un JWT firmado con HS256.
2. El cliente presentará el JWT a la API de transacciones, que validará el token antes de procesar una operación simulada.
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
