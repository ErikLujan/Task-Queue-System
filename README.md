# Task Queue System

Backend asíncrono de procesamiento de tareas construido con Python, FastAPI, Celery, Redis y PostgreSQL. Expone una API HTTP para encolar trabajos de larga duración (emails, procesamiento de imágenes y generación de reportes) que son ejecutados en segundo plano por workers independientes, con registro completo del ciclo de vida de cada job en la base de datos, notificaciones por webhook y foco en seguridad.

---

## Descripción general

El sistema permite a un cliente autenticado con JWT encolar tareas mediante endpoints HTTP, que quedan persistidas en la tabla `jobs` con estado, prioridad y payload. Un worker de Celery consume la tarea desde la cola correspondiente, actualiza el estado en PostgreSQL (`pending` → `running` → `success` / `failure`, con `retrying` ante reintentos) y, si el job incluía una `webhook_url`, notifica el resultado final por HTTP.

La API también expone health checks reales de Redis y PostgreSQL (`GET /health`), métricas en formato Prometheus (`GET /metrics`), auditoría de acciones en `audit_logs`, rate limiting por IP, headers de seguridad, limpieza periódica de archivos temporales y un schedule de tareas de mantenimiento gestionado por Celery Beat.

---

## Arquitectura

```mermaid
flowchart TB
    Cliente["Cliente HTTP<br/>Swagger UI / curl / app"]

    subgraph API["API FastAPI (uvicorn)"]
        direction TB
        MW["Middlewares<br/>Metrics · RequestSizeLimit · SecurityHeaders<br/>TrustedHost · CORS"]
        RL["Rate limiter (slowapi)"]
        ROUTERS["Routers<br/>/auth: register · login · refresh · logout · me<br/>/jobs: email · image · report · estado · detalle"]
        SERVICES["Services<br/>auth · queue · audit · metrics"]
        MW --> RL --> ROUTERS --> SERVICES
    end

    subgraph PG["PostgreSQL 16"]
        direction TB
        T_USERS[("users")]
        T_JOBS[("jobs")]
        T_AUDIT[("audit_logs")]
    end

    subgraph REDIS["Redis 7"]
        direction TB
        Q_EMAILS(["cola emails"])
        Q_IMAGES(["cola images"])
        Q_REPORTS(["cola reports"])
        Q_DEFAULT(["cola default"])
        BL["blacklist de tokens revocados"]
    end

    subgraph WORKERS["Celery Worker"]
        W_EMAIL["send_email"]
        W_IMAGE["process_image"]
        W_REPORT["generate_report"]
        W_MAINT["cleanup_tmp_files<br/>system_health_check<br/>refresh_metrics"]
    end

    BEAT["Celery Beat<br/>schedule en celery_app.py"]
    HOOK["Webhook HTTP POST<br/>al finalizar el job"]

    subgraph OBS["Observabilidad"]
        PROM["Prometheus :9090"]
        GRAF["Grafana :3000"]
        FLOWER["Flower :5555"]
    end

    Cliente --> MW
    SERVICES --> T_USERS
    SERVICES --> T_JOBS
    SERVICES --> T_AUDIT
    SERVICES -->|send_task con prioridad| Q_EMAILS
    SERVICES -->|send_task con prioridad| Q_IMAGES
    SERVICES -->|send_task con prioridad| Q_REPORTS
    ROUTERS -.->|logout / refresh| BL
    Q_EMAILS --> W_EMAIL
    Q_IMAGES --> W_IMAGE
    Q_REPORTS --> W_REPORT
    Q_DEFAULT --> W_MAINT
    BEAT --> Q_DEFAULT
    BEAT --> Q_REPORTS
    W_EMAIL --> T_JOBS
    W_IMAGE --> T_JOBS
    W_REPORT --> T_JOBS
    W_MAINT --> T_JOBS
    W_EMAIL --> HOOK
    W_IMAGE --> HOOK
    W_REPORT --> HOOK
    PROM -->|scrape GET /metrics| API
    GRAF --> PROM
    FLOWER -->|inspecciona workers y colas| REDIS
```

[Image: diagrama de arquitectura de task-queue-system] -> Exportá el diagrama Mermaid de esta sección a PNG o SVG (por ejemplo con mermaid.live o la extensión de Mermaid en VS Code), guardalo en el repo (p. ej. `docs/architecture.png`) e incrustalo acá con `![Arquitectura](docs/architecture.png)`.

---

## Ciclo de vida de un job

```mermaid
sequenceDiagram
    autonumber
    participant Cliente
    participant API as FastAPI
    participant DB as PostgreSQL
    participant Redis as Redis (broker)
    participant Worker as Celery Worker
    participant Hook as webhook_url (opcional)

    Cliente->>API: POST /jobs/email (JWT + payload)
    API->>API: Valida JWT, Host, schema y sanitiza strings
    API->>DB: INSERT job (status=pending, priority=N, payload JSONB)
    API->>DB: COMMIT (job visible para el worker)
    API->>Redis: send_task a la cola emails (priority=N)
    Redis-->>API: task id
    API->>DB: UPDATE jobs.celery_task_id y COMMIT
    API->>DB: INSERT audit_logs (action=enqueue_job)
    API-->>Cliente: 202 Accepted (JobResponse)

    Redis->>Worker: entrega send_email(job_id, payload)
    Worker->>DB: UPDATE job (status=running)
    Worker->>Worker: procesa la tarea
    alt resultado exitoso
        Worker->>DB: UPDATE job (status=success, result)
    else error definitivo (agota reintentos)
        Worker->>DB: UPDATE job (status=failure, error_message)
    end
    opt webhook_url presente en estado final
        Worker->>Hook: POST {job_id, status, result, error}
        Hook-->>Worker: 2xx (hasta 3 intentos ante timeout, red o 5xx)
    end

    Cliente->>API: GET /jobs/{job_id} (JWT)
    API->>DB: SELECT job
    API-->>Cliente: 200 JobResponse
```

Estados posibles de un job (`JobStatus`): `pending`, `running`, `success`, `failure`, `retrying`, `revoked`. Si Celery no puede recibir la tarea al encolar, el job se marca `failure` y el endpoint responde 503.

---

## Stack tecnológico

Versiones fijadas en `uv.lock` / `pyproject.toml`.

| Componente              | Tecnología                                                                 | Versión / nota                                              |
|-------------------------|----------------------------------------------------------------------------|-------------------------------------------------------------|
| Lenguaje                | Python                                                                     | 3.11.5 local (`.python-version` = 3.11; `>=3.11`)           |
| API HTTP                | FastAPI + Uvicorn + Starlette                                              | 0.135.1 / 0.41.0 / 1.10.0                                   |
| Autenticación           | PyJWT (HS256) + bcrypt                                                     | 2.15.1 / 5.0.0                                              |
| Validación              | Pydantic v2 + pydantic-settings                                            | 2.12.5 / 2.16.4                                             |
| ORM y migraciones       | SQLAlchemy 2.x async (`asyncpg`) + sync (`psycopg2-binary`) + Alembic      | SQLAlchemy 2.0.48 (`<2.1.0`), asyncpg 0.32.0, psycopg2 2.9.11, Alembic 1.18.4 |
| Base de datos           | PostgreSQL                                                                 | 16 (`postgres:16-alpine` en compose)                        |
| Cola de tareas          | Celery 5                                                                   | 5.6.2                                                       |
| Broker / backend        | Redis 7 + redis-py                                                         | 7 (`redis:7-alpine` en compose), cliente 7.3.0              |
| Rate limiting           | slowapi                                                                    | 0.1.9                                                       |
| Cliente HTTP (webhooks) | httpx                                                                      | 0.28.1                                                      |
| Procesamiento de imagen | Pillow                                                                     | 13.0.0                                                      |
| Logging                 | structlog                                                                  | 25.5.0                                                      |
| Métricas                | prometheus-client + Prometheus + Grafana                                   | 0.24.1; imágenes `prom/prometheus:latest`, `grafana/grafana:latest` |
| Monitoreo de workers    | Flower                                                                     | 2.0.1                                                       |
| Gestor de paquetes      | uv                                                                         | `pyproject.toml` + `uv.lock`                                |
| Contenedores            | Podman + podman compose                                                    | `docker-compose.yml`                                        |
| Calidad                 | ruff + mypy + pytest (+pytest-asyncio, pytest-cov, fakeredis) + pip-audit + bandit | ruff 0.15.5, mypy 1.19.1, pytest 9.2.0, pip-audit 2.10.1, bandit 1.9.4 |

---

## Seguridad

### Autenticación y autorización

- JWT firmado con PyJWT usando HS256 y `SECRET_KEY` (mínimo 32 caracteres). Claims: `sub` (UUID del usuario), `role`, `type`, `exp`, `iat`.
- Access token con expiración de 15 minutos; refresh token con expiración de 7 días.
- Rotación de refresh token en `POST /auth/refresh`: el refresh token usado se revoca en Redis antes de emitir el par nuevo.
- `POST /auth/logout` revoca access token y refresh token (204 No Content). Los tokens revocados se guardan en Redis como `blacklist:<token>` con TTL igual al tiempo restante de expiración.
- Contraseñas hasheadas con bcrypt (12 rounds); hash y verificación truncan a 72 bytes (límite de bcrypt). El registro exige contraseña de 8 a 64 caracteres con mayúscula, minúscula, número y símbolo.
- Login con mensaje genérico (`Credenciales incorrectas.`) tanto para email inexistente como para contraseña incorrecta o usuario inactivo.
- Roles `user` y `admin` (`UserRole`). `require_user` protege los endpoints de `/jobs` y `/auth/me`; `require_admin` está definido en `src/api/auth_dependencies.py` y todavía no se usa en ningún endpoint.
- El chequeo de blacklist en Redis es fail-open: si Redis no responde, se registra el error y no se bloquea la autenticación.

### Capa HTTP

- Rate limiting por IP con slowapi en los endpoints de negocio (límites en la tabla de endpoints).
- `TrustedHostMiddleware` con `ALLOWED_HOSTS`, más la dependencia `verify_host` en los endpoints de auth y jobs (valida el header `Host` contra la misma lista).
- Security headers en todas las respuestas: `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `X-XSS-Protection: 1; mode=block`, `Strict-Transport-Security: max-age=63072000; includeSubDomains`, `Referrer-Policy: strict-origin-when-cross-origin`, `Permissions-Policy`, `Content-Security-Policy` y `Cache-Control: no-store`.
- Límite de tamaño de request según `Content-Length` (`MAX_FILE_SIZE_MB`, por defecto 10 MB): responde 413 si se excede.
- CORS por entorno: en desarrollo permite `http://localhost:3000`, `http://localhost:8000`, `http://127.0.0.1:3000` y `http://127.0.0.1:8000`; en producción lee `ALLOWED_ORIGINS` (lista separada por comas).
- Swagger UI (`/docs`) y ReDoc (`/redoc`) solo se habilitan con `DEBUG=true`.

### Datos y archivos

- Acceso a datos exclusivamente vía SQLAlchemy ORM (consultas parametrizadas, sin SQL crudo).
- `sanitize_string` se aplica a cada campo string del payload antes de la validación de tipos: detecta patrones de inyección SQL, path traversal (`../` o `..\`) y null bytes, y lanza `SecurityError` (la API responde 400).
- Schemas Pydantic estrictos: `subject` 1–150 caracteres, `body` 1–5000, `webhook_url` como `AnyHttpUrl`, operaciones de imagen limitadas a `{resize, grayscale, rotate, flip, compress}`, `output_format` en `jpeg|png|webp`, `report_type` en `csv|pdf|excel`, claves de filtros `^[a-zA-Z0-9_]{1,50}$` y valores string de hasta 200 caracteres.
- Archivos: `validate_file` verifica que el path resuelto esté dentro de `TMP_UPLOAD_DIR`, que el archivo exista, que no supere `MAX_FILE_SIZE_MB` y que el MIME detectado esté permitido (`ALLOWED_IMAGE_TYPES`: `image/jpeg`, `image/png`, `image/webp`). `secure_filename` sanitiza el nombre y agrega un hash aleatorio de 8 caracteres hexadecimales.

### Workers e infraestructura

- Celery serializa tareas, resultados y eventos solo en JSON (`accept_content=["json"]`); pickle deshabilitado.
- `task_acks_late=True`, `task_reject_on_worker_lost=True`, `task_max_retries=3`, `task_soft_time_limit=300` y `task_time_limit=600` (configurables por entorno).
- Redis protegido con `--requirepass` (contraseña desde `REDIS_PASSWORD`).
- Sin credenciales en el código: todas las variables sensibles se leen de entorno; `.env` está en `.gitignore` y `.env.example` documenta la plantilla.

---

## Funcionalidades

### Prioridades en la cola

Cada job acepta una prioridad de 0 a 9 (0 = más alta, 9 = más baja; por defecto 5). La prioridad se persiste en `jobs.priority` y se pasa a `celery_app.send_task(..., priority=priority)` al encolar. El ruteo de tareas se define en `src/workers/celery_app.py` (`emails`, `images`, `reports`) y el encolado usa la cola derivada del tipo de job.

```json
{
  "recipient": "usuario@ejemplo.com",
  "subject": "Urgente",
  "body": "Mensaje prioritario.",
  "priority": 0
}
```

### Notificaciones por webhook

Cualquier job puede incluir `webhook_url` (validada como URL HTTP/HTTPS por Pydantic). Cuando el worker alcanza un estado final (`success` o `failure`), envía un `POST` a esa URL con el resultado. El payload entregado es:

```json
{
  "job_id": "7f1c2a90-4d0e-4f36-9d3c-2a6b8e5f1a23",
  "status": "success",
  "result": {
    "job_id": "7f1c2a90-4d0e-4f36-9d3c-2a6b8e5f1a23",
    "output_path": "tmp/outputs/7f1c2a90-4d0e-4f36-9d3c-2a6b8e5f1a23.jpeg"
  },
  "error": null
}
```

Intentos: hasta 3, con timeout total de 10 s y de conexión de 5 s. Se reintenta ante timeout, error de red o respuesta 5xx; una respuesta 4xx no se reintenta. Un fallo del webhook se registra en el log y no modifica el estado del job. No hay firma HMAC ni backoff entre intentos.

```json
{
  "recipient": "usuario@ejemplo.com",
  "subject": "Con webhook",
  "body": "Notificame cuando termine.",
  "webhook_url": "https://mi-servidor.com/webhook"
}
```

### Tareas disponibles

| Tipo   | Endpoint           | Cola      | Tarea Celery                                  | Comportamiento actual                                                                 |
|--------|--------------------|-----------|-----------------------------------------------|---------------------------------------------------------------------------------------|
| email  | `POST /jobs/email` | `emails`  | `src.tasks.email_tasks.send_email`            | Simulada: registra el envío y devuelve `{"status": "sent", ...}`; no se conecta a un servidor SMTP |
| image  | `POST /jobs/image` | `images`  | `src.tasks.image_tasks.process_image`         | Procesa la imagen de `TMP_UPLOAD_DIR` con Pillow y guarda en `TMP_OUTPUT_DIR/{job_id}.{formato}` |
| report | `POST /jobs/report`| `reports` | `src.tasks.report_tasks.generate_report`      | CSV con filas de ejemplo; PDF y Excel son archivos de texto placeholder; los filtros se validan pero no se aplican |

Operaciones de imagen soportadas: `grayscale`, `flip` (horizontal), `rotate` (90, 180 o 270 grados), `resize` (por defecto 800x600; el handler acepta 1–4000 px de ancho y alto) y `compress` (calidad 85 para JPEG). Límite de píxeles: 50.000.000. Errores transitorios reintentan con `countdown=2**retries` hasta el máximo configurado.

### Auditoría

Las acciones relevantes se registran en la tabla `audit_logs` con usuario, acción, recurso, ID de recurso, IP, User-Agent (máximo 255 caracteres), `extra` en JSONB y timestamps UTC. Acciones registradas actualmente: `register`, `login`, `logout` y `enqueue_job` (con `extra` que incluye `job_type` y el destinatario, archivo o `dataset_id` según el tipo).

`log_action` no interrumpe el flujo principal: si el insert falla, hace rollback de la sesión y registra un warning. La sesión de DB utilizada es la de la request, por lo que el commit de auditoría incluye cualquier cambio pendiente en esa misma sesión.

```sql
SELECT action, resource, resource_id, ip_address, created_at
FROM audit_logs
ORDER BY created_at DESC;
```

---

## Observabilidad

### Health check

`GET /health` consulta Redis (ping) y PostgreSQL (`SELECT 1`) y devuelve 200 si todo está `ok` o 503 si algún servicio falla. Respuesta esperada con todo operativo:

```json
{
  "status": "ok",
  "services": {
    "redis": { "status": "ok" },
    "database": { "status": "ok" }
  }
}
```

Si un servicio falla, su entrada incluye `{"status": "error", "detail": "<mensaje>"}` y el estado global es `"degraded"`.

[Image: respuesta JSON de GET /health] -> Capturá la respuesta de `http://localhost:8000/health` (o el puerto usado, p. ej. 8080) con Redis y PostgreSQL levantados, mostrando `status: ok` y ambos servicios.

### Métricas Prometheus

`GET /metrics` expone un `CollectorRegistry` propio definido en `src/core/metrics.py`. Antes de responder, consulta la base para actualizar los gauges de estado de jobs. `MetricsMiddleware` registra requests HTTP y latencia, excluyendo `/metrics`, `/health`, `/docs`, `/redoc` y `/openapi.json`, y reemplaza UUIDs por `{id}` en el label `endpoint`.

| Métrica                         | Tipo      | Labels                           | Descripción                                                    |
|---------------------------------|-----------|----------------------------------|----------------------------------------------------------------|
| `jobs_total`                    | Counter   | `job_type`                       | Jobs procesados por tipo (incrementado al iniciar la tarea)    |
| `jobs_by_status`                | Gauge     | `status`                         | Cantidad actual de jobs por estado (se recalcula desde la DB)  |
| `job_processing_seconds`        | Histogram | `job_type`, `status`             | Duración del procesamiento de jobs en segundos                 |
| `job_errors_total`              | Counter   | `job_type`                       | Jobs fallidos por tipo (estados finales)                       |
| `job_retries_total`             | Counter   | `job_type`                       | Reintentos de tareas por tipo                                  |
| `http_requests_total`           | Counter   | `method`, `endpoint`, `status_code` | Cantidad de requests HTTP                                   |
| `http_request_duration_seconds` | Histogram | `method`, `endpoint`             | Latencia de requests HTTP                                      |

Prometheus (`http://localhost:9090`) usa `prometheus.yml`, que scrapea cada 15 s el target `host.docker.internal:8000`; si la API corre en otro puerto en el host, actualizá el target. Grafana (`http://localhost:3000`) viene en `docker-compose.yml` con usuario y contraseña de `.env` y registro deshabilitado, pero el repo no incluye provisioning de datasource ni dashboards: hay que configurar Prometheus (`http://prometheus:9090`) como datasource y armar los paneles con las métricas anteriores.

Grafana:

[Image: dashboard de Grafana con métricas de task-queue-system] -> Capturá el panel de Grafana en `http://localhost:3000` tras agregar el datasource Prometheus y graficar series de `/metrics` (`jobs_total`, `jobs_by_status`, `http_requests_total`, `http_request_duration_seconds`) después de encolar y procesar algunos jobs.

Flower (`http://localhost:5555`, bindeado a `127.0.0.1`, con `--basic_auth` de `FLOWER_USER`/`FLOWER_PASSWORD`) muestra en tiempo real workers, colas, tareas en ejecución e historial.

[Image: panel de Flower] -> Capturá `http://localhost:5555` con el worker y Beat corriendo y al menos un job encolado o procesado, mostrando la lista de workers y las tareas.

### Logging

Logging estructurado con structlog: salida legible por consola en `development` y JSON en `staging`/`production`. Eventos frecuentes: `app_started`, `app_shutdown`, `job_enqueued`, `enqueue_failed`, `job_status_updated`, `email_job_requested`, `image_job_requested`, `report_job_requested`, `user_registered`, `user_logged_in`, `token_revoked`, `tokens_refreshed`, `user_logged_out`, `request_body_too_large`, `webhook_dispatched`, `webhook_timeout`, `webhook_failed`, `webhook_exhausted`, `task_started`, `task_finished`, `task_failed_permanently`, `task_retrying`, `task_permanent_failure`, `cleanup_completed`, `audit_log_failed`.

---

## Estructura del proyecto

```text
task-queue-system/
├── src/
│   ├── api/
│   │   ├── auth_dependencies.py    # require_user y require_admin
│   │   ├── auth_routes.py          # /auth: register, login, logout, refresh, me
│   │   ├── dependencies.py         # verify_host (header Host)
│   │   └── routes.py               # /jobs: email, image, report, estado, detalle
│   ├── core/
│   │   ├── auth.py                 # Hashing bcrypt, JWT PyJWT y blacklist en Redis
│   │   ├── config.py               # Settings (pydantic-settings) desde .env
│   │   ├── cors.py                 # Orígenes permitidos por entorno
│   │   ├── database.py             # Engine/sesión async y sync (workers)
│   │   ├── exceptions.py           # Excepciones de dominio
│   │   ├── logging.py              # Configuración de structlog
│   │   ├── metrics.py              # Métricas Prometheus
│   │   ├── metrics_middleware.py   # Middleware de métricas HTTP
│   │   ├── rate_limiter.py         # Limiter de slowapi
│   │   ├── security.py             # Sanitización, validación de archivos y nombres
│   │   └── security_middleware.py  # Límite de tamaño de request y security headers
│   ├── models/
│   │   ├── audit_log.py            # AuditLog
│   │   ├── base.py                 # Base declarativa + TimestampMixin
│   │   ├── job.py                  # Job, JobStatus, JobType
│   │   └── user.py                 # User, UserRole
│   ├── monitoring/
│   │   └── health.py               # check_redis, check_database, full_health_report
│   ├── schemas/
│   │   ├── auth.py                 # Register, Login, Refresh, Token, UserResponse
│   │   ├── job.py                  # JobResponse, JobDetailResponse
│   │   └── task_payload.py         # Payloads de email, image y report + sanitización
│   ├── services/
│   │   ├── audit_service.py        # log_action
│   │   ├── auth_service.py         # register_user, login_user, refresh_tokens, logout_user
│   │   ├── metrics_service.py      # refresh_job_status_metrics
│   │   ├── queue_service.py        # enqueue_job, get_job, actualización de estado
│   │   ├── storage_service.py      # save_upload, delete_file, cleanup_directory
│   │   └── webhook_service.py      # dispatch_webhook
│   ├── tasks/
│   │   ├── email_tasks.py          # send_email + BaseTask + _update_job_state
│   │   ├── image_tasks.py          # process_image
│   │   └── report_tasks.py         # generate_report + tareas de mantenimiento
│   ├── utils/
│   │   ├── file_utils.py           # ensure_tmp_dirs, get_output_path
│   │   └── validators.py           # validate_uuid, validate_pagination
│   └── workers/
│       ├── beat_schedule.py        # Schedule legacy duplicado (no importado)
│       └── celery_app.py           # App Celery, colas, rutas, beat_schedule y signals
├── migrations/                     # Alembic: env.py y 5 revisiones en versions/
├── tests/
│   ├── conftest.py                 # Fixtures: fakeredis, sesiones DB, disposal del engine
│   ├── integration/
│   │   ├── test_celery_email_task.py
│   │   ├── test_celery_maintenance.py
│   │   ├── test_celery_report_task.py
│   │   ├── test_health.py
│   │   └── test_job_enqueue.py
│   └── unit/
│       ├── test_audit_service.py
│       ├── test_image_tasks.py
│       ├── test_metrics_service.py
│       ├── test_schemas.py
│       ├── test_security.py
│       ├── test_storage_service.py
│       ├── test_validators.py
│       └── test_webhook_service.py
├── .env.example                    # Plantilla de variables de entorno
├── .gitignore
├── .python-version                 # 3.11
├── AGENTS.md                       # Reglas de trabajo para agentes
├── Dockerfile                      # Imagen de la API/workers (python:3.12-slim)
├── FINAL_REPORT.md                 # Historial de fases de verificación y cambios
├── README.md
├── alembic.ini
├── celeryconfig.py                 # Config externa legacy de Celery (no referenciada)
├── docker-compose.yml              # redis, postgres, api, worker, beat, flower, prometheus, grafana
├── handoff.md                      # Estado y traspaso del proyecto
├── main.py                         # App FastAPI, middlewares, /health y /metrics
├── prometheus.yml                  # Configuración de scraping
├── pyproject.toml                  # Dependencias y constraints de uv
├── render.yml                      # Blueprint de despliegue en Render (api, worker, beat)
├── uv.lock
└── tmp/                            # uploads/ y outputs/ generados en runtime (gitignored)
```

---

## Instalación y puesta en marcha

### Requisitos previos

- Python 3.11.5
- [uv](https://docs.astral.sh/uv/)
- Podman y Podman Compose
- `curl` o Postman para probar la API

### 1. Instalar dependencias

```bash
cd task-queue-system
uv sync
```

`uv` crea `.venv` automáticamente si no existe. Para respetar exactamente el lockfile sin actualizarlo: `uv sync --frozen`.

### 2. Configurar variables de entorno

```bash
cp .env.example .env
```

Editá `.env` con tus valores. Los campos a completar están marcados con `<...>`. Para generar `SECRET_KEY`:

```bash
uv run python -c "import secrets; print(secrets.token_hex(32))"
```

### 3. Levantar Redis y PostgreSQL

```bash
podman compose up -d redis postgres
```

Esperá a que ambos contenedores queden `healthy` (`podman inspect --format "{{.State.Health.Status}}" tqs_redis tqs_postgres`). Puertos publicados: Redis `6379`, PostgreSQL `5432`.

### 4. Aplicar migraciones

```bash
uv run alembic upgrade head
```

Verificar que el modelo y las migraciones coincidan: `uv run alembic check`.

### 5. Levantar la API

```bash
uv run uvicorn main:app --reload
```

Disponible en `http://localhost:8000`; Swagger UI en `http://localhost:8000/docs` cuando `DEBUG=true`. Los directorios `TMP_UPLOAD_DIR` y `TMP_OUTPUT_DIR` se crean al arrancar.

Nota para Windows: si el puerto 8000 está reservado por Hyper-V o bloqueado (`WinError 10013`), usá otro puerto, por ejemplo `--port 8080` (verificado en este entorno). Si levantás Prometheus desde compose, recordá actualizar el target de `prometheus.yml` (`host.docker.internal:<puerto>`).

### 6. Levantar worker y Beat

En terminales separadas. Linux/macOS:

```bash
uv run celery -A src.workers.celery_app.celery_app worker --loglevel=info --queues=emails,images,reports,default --concurrency=4
uv run celery -A src.workers.celery_app.celery_app beat --loglevel=info
```

Windows (el pool `prefork` falla con `PermissionError`, usar `solo` y concurrencia 1):

```powershell
uv run celery -A src.workers.celery_app.celery_app worker --loglevel=info --queues=emails,images,reports,default --concurrency=1 --pool=solo
uv run celery -A src.workers.celery_app.celery_app beat --loglevel=info
```

Beat registra: `cleanup_tmp_files` (diario 03:00 UTC, cola `reports`), `system_health_check` (cada 5 minutos, cola `default`) y `refresh_metrics` (cada 1 minuto, cola `default`).

### 7. Flower (opcional)

```bash
uv run celery -A src.workers.celery_app.celery_app flower --port=5555 --basic_auth=<FLOWER_USER>:<FLOWER_PASSWORD>
```

Disponible en `http://localhost:5555`.

### 8. Stack completo con contenedores (alternativa)

```bash
podman compose up -d --build
podman compose stop api
```

Levanta Redis, PostgreSQL, API (puerto 8000), worker (`--concurrency=4`), Beat, Flower (`127.0.0.1:5555`), Prometheus (`:9090`) y Grafana (`:3000`). El servicio `api` se detiene si preferís correr la API localmente con `uvicorn --reload` sin conflicto de puerto. En Windows el build puede fallar por resolución DNS dentro del contenedor; en ese caso usá los pasos 3–7 en el host.

Para detener todo: `podman compose down`.

---

## Uso

Documentación interactiva: `http://localhost:8000/docs` con `DEBUG=true` (ajustá el puerto si usás otro, por ejemplo 8080). ReDoc en `/redoc`.

[Image: Swagger UI en /docs] -> Capturá `http://localhost:8000/docs` (o el puerto usado, p. ej. 8080) con `DEBUG=true`, mostrando los grupos `auth`, `jobs` y `monitoring` (`/metrics` no aparece porque está excluido del schema OpenAPI).

### Flujo básico con curl

Base: `http://localhost:8000` (reemplazar por el puerto elegido si aplica).

**1. Registrarse**

```bash
curl -X POST http://localhost:8000/auth/register \
  -H "Content-Type: application/json" \
  -d '{"email": "usuario@ejemplo.com", "password": "MiPass@123"}'
```

**2. Iniciar sesión**

```bash
curl -X POST http://localhost:8000/auth/login \
  -H "Content-Type: application/json" \
  -d '{"email": "usuario@ejemplo.com", "password": "MiPass@123"}'
```

Respuesta: `{"access_token": "...", "refresh_token": "...", "token_type": "bearer"}`.

**3. Encolar un job**

```bash
curl -X POST http://localhost:8000/jobs/email \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer <access_token>" \
  -d '{
    "recipient": "destino@ejemplo.com",
    "subject": "Asunto",
    "body": "Contenido del mensaje.",
    "priority": 3,
    "webhook_url": "https://mi-servidor.com/webhook"
  }'
```

Respuesta 202 con `JobResponse`: `id`, `celery_task_id`, `job_type`, `status`, `priority`, `retry_count`, `error_message`, `created_at`, `updated_at`.

**4. Consultar estado y detalle**

```bash
curl http://localhost:8000/jobs/<job_id> \
  -H "Authorization: Bearer <access_token>"

curl http://localhost:8000/jobs/<job_id>/detail \
  -H "Authorization: Bearer <access_token>"
```

**5. Refrescar tokens y cerrar sesión**

```bash
curl -X POST http://localhost:8000/auth/refresh \
  -H "Content-Type: application/json" \
  -d '{"refresh_token": "<refresh_token>"}'

curl -X POST http://localhost:8000/auth/logout \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer <access_token>" \
  -d '{"refresh_token": "<refresh_token>"}'
```

### Endpoints

**Autenticación**

| Método | Endpoint         | Descripción                                        | Rate limit | Respuestas                          |
|--------|------------------|----------------------------------------------------|------------|-------------------------------------|
| POST   | `/auth/register` | Registra un usuario nuevo (rol `user`)             | 5/min      | 201, 400 (email ya registrado), 422 |
| POST   | `/auth/login`    | Valida credenciales y emite par de tokens          | 10/min     | 200, 401, 422                       |
| POST   | `/auth/refresh`  | Rota el refresh token y emite tokens nuevos        | 10/min     | 200, 401, 422                       |
| POST   | `/auth/logout`   | Revoca access y refresh token (requiere Bearer)    | 10/min     | 204, 401, 422                       |
| GET    | `/auth/me`       | Datos del usuario autenticado (requiere Bearer)    | 60/min     | 200, 401, 403                       |

**Jobs** (requieren `Authorization: Bearer <access_token>`)

| Método | Endpoint             | Descripción                                              | Rate limit | Respuestas                                        |
|--------|----------------------|----------------------------------------------------------|------------|---------------------------------------------------|
| POST   | `/jobs/email`        | Encola envío de email                                    | 10/min     | 202, 400, 422, 503 (broker no disponible)         |
| POST   | `/jobs/image`        | Encola procesamiento de imagen                           | 20/min     | 202, 400, 422, 503                                |
| POST   | `/jobs/report`       | Encola generación de reporte                             | 5/min      | 202, 400, 422, 503                                |
| GET    | `/jobs/{job_id}`     | Consulta estado de un job (`JobResponse`)                | 60/min     | 200, 400 (UUID inválido), 404, 401                |
| GET    | `/jobs/{job_id}/detail` | Detalle completo con `payload` y `result`             | 30/min     | 200, 400 (UUID inválido), 404, 401                |

**Sistema**

| Método | Endpoint   | Descripción                                              | Respuestas        |
|--------|------------|----------------------------------------------------------|-------------------|
| GET    | `/health`  | Health check de Redis y PostgreSQL                       | 200, 503          |
| GET    | `/metrics` | Métricas en formato Prometheus (fuera del schema OpenAPI)| 200               |
| GET    | `/docs`    | Swagger UI (solo con `DEBUG=true`)                       | 200 / 404         |
| GET    | `/redoc`   | ReDoc (solo con `DEBUG=true`)                            | 200 / 404         |

---

## Variables de entorno

Definidas en `.env.example` y cargadas por `src/core/config.py` (`Settings`). Los campos sin valor por defecto son obligatorios.

| Variable                    | Descripción                                                                 | Default / ejemplo                          |
|-----------------------------|-----------------------------------------------------------------------------|--------------------------------------------|
| `APP_NAME`                  | Nombre de la aplicación (título de FastAPI)                                 | `"Task Queue System"`                      |
| `ENVIRONMENT`               | Entorno: `development`, `staging` o `production`                            | `development`                              |
| `DEBUG`                     | Habilita Swagger UI, ReDoc y logs en nivel DEBUG                            | `true`                                     |
| `REDIS_PASSWORD`            | Contraseña de Redis (obligatoria)                                           | `<una_contraseña_segura>`                  |
| `REDIS_URL`                 | URL de conexión a Redis (broker, backend y blacklist)                       | `redis://:<password>@localhost:6379/0`     |
| `REDIS_MAX_CONNECTIONS`     | Límite del pool de Redis/Celery                                             | `20`                                       |
| `DB_USER`                   | Usuario de PostgreSQL (obligatorio)                                         | `<tu_usuario>`                             |
| `DB_PASSWORD`               | Contraseña de PostgreSQL (obligatorio)                                      | `<una_contraseña_segura>`                  |
| `DB_NAME`                   | Nombre de la base (obligatorio)                                             | `taskqueue`                                |
| `DATABASE_URL`              | URL de PostgreSQL (`postgresql://...`; el código agrega `+asyncpg`/`+psycopg2`) | `postgresql://<user>:<pass>@localhost:5432/taskqueue` |
| `CELERY_TASK_MAX_RETRIES`   | Reintentos máximos por tarea                                                | `3`                                        |
| `CELERY_TASK_SOFT_TIME_LIMIT` | Límite blando de ejecución de tareas (segundos)                           | `300`                                      |
| `CELERY_TASK_HARD_TIME_LIMIT` | Límite duro de ejecución de tareas (segundos)                             | `600`                                      |
| `MAX_FILE_SIZE_MB`          | Tamaño máximo de archivo y de body de request (1–100)                       | `10`                                       |
| `TMP_UPLOAD_DIR`            | Directorio de uploads temporales                                            | `tmp/uploads`                              |
| `TMP_OUTPUT_DIR`            | Directorio de archivos de salida                                            | `tmp/outputs`                              |
| `SECRET_KEY`                | Clave de firma JWT (mínimo 32 caracteres, obligatoria)                      | `<valor_generado>`                         |
| `ALLOWED_HOSTS`             | Lista JSON de hosts permitidos (TrustedHost y `verify_host`)                | `["localhost","127.0.0.1","host.docker.internal"]` |
| `FLOWER_USER`               | Usuario de Flower (obligatorio en Settings)                                 | `<tu_usuario>`                             |
| `FLOWER_PASSWORD`           | Contraseña de Flower (obligatorio en Settings)                              | `<una_contraseña_segura>`                  |
| `GRAFANA_USER`              | Usuario admin de Grafana (obligatorio en Settings)                          | `admin`                                    |
| `GRAFANA_PASSWORD`          | Contraseña admin de Grafana (obligatorio en Settings)                       | `<una_contraseña_segura>`                  |

Variables opcionales reconocidas por `Settings` que no están en `.env.example`:

| Variable              | Descripción                                                                 | Default                             |
|-----------------------|-----------------------------------------------------------------------------|-------------------------------------|
| `ALLOWED_ORIGINS`     | Orígenes CORS en producción, separados por coma (leída con `os.getenv` en `src/core/cors.py`) | vacío (ningún origen permitido)     |
| `ALLOWED_IMAGE_TYPES` | Lista JSON de MIME types de imagen permitidos para `process_image`          | `["image/jpeg","image/png","image/webp"]` |
| `DB_POOL_SIZE`        | Pool de conexiones SQLAlchemy (async y sync)                                | `10`                                |
| `DB_MAX_OVERFLOW`     | Overflow máximo del pool SQLAlchemy                                         | `20`                                |

---

## Comandos de calidad

Estado del baseline actual: 96 tests pasando, 0 errores, cobertura 82.84%, 0 errores de mypy, 0 vulnerabilidades en pip-audit y 1 falso positivo conocido de bandit.

| Comando                                                                              | Qué verifica                                       |
|--------------------------------------------------------------------------------------|----------------------------------------------------|
| `uv sync --frozen`                                                                   | Dependencias instaladas según `uv.lock`            |
| `uv run ruff check .`                                                                | Lint (0 errores)                                   |
| `uv run ruff format --check .`                                                       | Formato (sin cambios pendientes)                   |
| `uv run mypy --strict src`                                                           | Tipado estricto en `src/` (0 errores)              |
| `uv run pytest tests/ --cov=src --cov-report=term-missing --cov-fail-under=80`       | Tests con cobertura mínima del 80%                 |
| `uv run pip-audit`                                                                   | Vulnerabilidades conocidas en dependencias (0)     |
| `uv run bandit -r src`                                                               | Análisis de seguridad estático (1 falso positivo B105 sobre el string `"access"` en `src/core/auth.py`) |
| `uv run alembic upgrade head` y `uv run alembic check`                               | Migraciones aplicadas y sin cambios pendientes     |

Los tests de integración y de servicios usan PostgreSQL y Redis reales: levantá `podman compose up -d redis postgres` antes de correr `pytest` y ejecutá `podman compose down` al terminar. Para tareas Celery en Windows, usar `--pool=solo`.

---

## Limitaciones conocidas y roadmap

| Área                  | Estado           | Detalle                                                                                                                                                     |
|-----------------------|------------------|-------------------------------------------------------------------------------------------------------------------------------------------------------------|
| Arquitectura          | Deuda marcada    | No existe capa repository: los services (`auth_service`, `queue_service`, `audit_service`, `metrics_service`) y `monitoring/health.py` ejecutan queries SQLAlchemy directamente. |
| Código duplicado      | Deuda marcada    | `src/workers/beat_schedule.py` duplica el schedule activo de `src/workers/celery_app.py` y no se importa desde la aplicación.                               |
| Helpers sin uso       | Deuda marcada    | `require_admin` (`src/api/auth_dependencies.py`), `get_worker_db` (`src/core/database.py`) y `validate_pagination` (`src/utils/validators.py`, usado solo por tests). |
| Tareas                | Deuda marcada    | `BaseTask` y `_update_job_state` viven en `src/tasks/email_tasks.py` y son importados por `image_tasks.py` y `report_tasks.py`.                              |
| Seguridad             | Deuda marcada    | Contención de paths con `str.startswith` en `src/core/security.py` y `src/services/storage_service.py` (posible bypass por prefijo); `CORS_CONFIG["allow_headers"]` no incluye `Authorization`; `webhook_url` controlado por el usuario con riesgo de SSRF; `/health` devuelve el detalle crudo de excepciones; `RequestSizeLimitMiddleware` solo valida `Content-Length` (y un valor no numérico lanza `ValueError`). |
| Métricas / hooks      | Deuda marcada    | `refresh_job_status_metrics` usa el atributo privado `Counter._value.set()`; los hooks `BaseTask.on_failure`/`on_retry` buscan `job_type` dentro del payload, que no lo incluye, por lo que esas vías no incrementan `job_errors_total`/`job_retries_total`; `system_health_check` es un stub que reporta Redis OK sin consultar dependencias. |
| Implementaciones      | Parciales        | `send_email` simula el envío (sin SMTP); los reportes PDF y Excel son archivos de texto placeholder y los filtros se validan pero no se aplican; los webhooks no tienen firma HMAC ni backoff; `secure_filename` deja un punto final cuando el nombre no tiene sufijo; `audit_service` commitea la sesión del caller; `cleanup_directory` asume que el directorio existe. |
| Contenedores          | Limitación       | `podman compose up --build` puede fallar en Windows por resolución DNS dentro del contenedor; `Dockerfile` usa `python:3.12-slim` mientras el entorno local fijado es Python 3.11.5; Grafana no tiene datasource/dashboards provisionados. |
| Artefactos legacy     | Sin uso           | `requirements.txt` (ignorado por git, con versiones viejas) y `celeryconfig.py` (config externa de Celery no referenciada).                                  |
| Tests                 | Limitación       | Requieren PostgreSQL y Redis reales (no hay base en memoria); `fakeredis` se usa solo para el broker en fixtures unitarios.                                   |

**Roadmap sugerido:**

1. Corregir la contención de paths con `Path.is_relative_to` en `src/core/security.py` y `src/services/storage_service.py`, con tests de regresión.
2. Agregar `Authorization` a `CORS_CONFIG["allow_headers"]`, validar `webhook_url` contra destinos permitidos (mitigación SSRF) y no exponer el detalle de excepciones en `/health`.
3. Incorporar `job_type` al payload de las tareas o derivarlo del job para que los hooks actualicen `job_errors_total` y `job_retries_total`.
4. Eliminar `src/workers/beat_schedule.py` y los helpers sin uso, y mover `BaseTask`/`_update_job_state` a un módulo dedicado (`src/tasks/base.py`).
5. Evaluar una capa repository si se suman más consultas o se quiere testear la persistencia sin base real.
6. Implementar envío real de email, reportes PDF/Excel reales y filtros aplicados, y provisioning de datasource/dashboard de Grafana.
7. Agregar `ALLOWED_ORIGINS` a `.env.example`, alinear `Dockerfile` con Python 3.11 y retirar los artefactos legacy.
