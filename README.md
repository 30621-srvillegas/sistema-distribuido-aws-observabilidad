# Sistema Distribuido con Identidad JWT y Alertas Automáticas de Incidentes en AWS

Proyecto académico que simulará una fintech con dos microservicios independientes: un servicio de identidad y una API de transacciones. El proyecto está en su etapa inicial de desarrollo. El repositorio contiene la estructura base y una plantilla de variables de entorno; los servicios, la infraestructura y las alertas se implementarán en etapas posteriores.

## Tecnologías seleccionadas

- **Python 3.11 y Flask** para ambos microservicios.
- **PyJWT con HS256** para la firma y validación de tokens. Los usuarios de prueba se mantendrán en memoria, sin base de datos.
- **Prometheus** para recolectar métricas HTTP y **Grafana OSS** para visualizarlas y evaluar reglas de alerta. Las notificaciones se enviarán por la integración nativa de Grafana con **Telegram**.
- **Docker y Docker Compose** para ejecutar el sistema. El destino final será **Amazon EC2 con Ubuntu Server**.
- **Git y GitHub** para el control de versiones.

## Arquitectura prevista

1. El cliente se autenticará en el servicio de identidad y recibirá un JWT.
2. El cliente presentará el JWT a la API de transacciones, que validará el token antes de procesar una operación simulada.
3. Prometheus recolectará métricas HTTP de ambos servicios. Grafana consultará esas métricas para mostrar un tablero y enviar a Telegram alertas operativas y de seguridad.

## Estructura del repositorio

```text
.
├── .env.example           # Variables de entorno con valores ficticios
├── .gitignore             # Exclusiones de Git para secretos y archivos locales
├── README.md
├── servicio-identidad/    # Servicio de autenticación y JWT
├── api-transacciones/     # API protegida de transacciones simuladas
├── prometheus/            # Configuración futura de recolección de métricas
├── grafana/
│   ├── provisioning/      # Configuración futura de aprovisionamiento
│   └── dashboards/        # Tableros de observabilidad
└── scripts/               # Scripts de simulación de incidentes
```

Los directorios reservados contienen un `.gitkeep` para que Git pueda conservarlos mientras estén vacíos. `.env.example` usa valores ficticios; los valores reales se guardarán en un `.env` local. Las credenciales de Telegram se configurarán más adelante directamente en Grafana.
