"""Punto de entrada de la API FastAPI de task-queue-system.

Configura la aplicación, middlewares de seguridad y métricas, el ciclo de vida
y los endpoints de infraestructura (`/health` y `/metrics`).
"""

import json
from contextlib import asynccontextmanager
from typing import AsyncGenerator

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded

from src.core.config import settings
from src.core.cors import CORS_CONFIG
from src.core.exceptions import SecurityError, ValidationError
from src.core.logging import setup_logging, get_logger
from src.core.rate_limiter import limiter
from src.core.security_middleware import (
    RequestSizeLimitMiddleware,
    SecurityHeadersMiddleware,
)
from src.utils.file_utils import ensure_tmp_dirs
from src.api.routes import router
from src.api.auth_routes import router as auth_router
from src.monitoring.health import full_health_report

from prometheus_client import generate_latest, CONTENT_TYPE_LATEST
from src.core.metrics import REGISTRY
from src.core.metrics_middleware import MetricsMiddleware
from src.core.database import get_db

setup_logging()
logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """
    Maneja el ciclo de vida de la aplicación.
    Se ejecuta al arrancar y al apagar el servidor.

    **Args:**
        app: Instancia de FastAPI (requerida por el protocolo de lifespan).
    """
    ensure_tmp_dirs()
    logger.info("app_started", environment=settings.environment)
    yield
    logger.info("app_shutdown")


app = FastAPI(
    title=settings.app_name,
    version="1.0.0",
    docs_url="/docs" if settings.debug else None,
    redoc_url="/redoc" if settings.debug else None,
    lifespan=lifespan,
)

# Rate limiter
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)


@app.exception_handler(SecurityError)
async def security_error_handler(request: Request, exc: SecurityError) -> JSONResponse:
    """
    Convierte SecurityError en una respuesta 400 Bad Request.

    **Args:**
        request: Request que disparó la excepción.
        exc: Excepción de seguridad capturada.

    **Returns:**
        JSONResponse con el detalle del error y status 400.
    """
    return JSONResponse(
        status_code=400,
        content={"detail": str(exc)},
    )


@app.exception_handler(ValidationError)
async def validation_error_handler(
    request: Request, exc: ValidationError
) -> JSONResponse:
    """
    Convierte ValidationError en una respuesta 400 Bad Request.

    **Args:**
        request: Request que disparó la excepción.
        exc: Excepción de validación capturada.

    **Returns:**
        JSONResponse con el detalle del error y status 400.
    """
    return JSONResponse(
        status_code=400,
        content={"detail": str(exc)},
    )


# Middlewares
app.add_middleware(RequestSizeLimitMiddleware)
app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.allowed_hosts)
app.add_middleware(CORSMiddleware, **CORS_CONFIG)
app.add_middleware(MetricsMiddleware)

app.include_router(router)
app.include_router(auth_router)


@app.get("/health", tags=["monitoring"])
async def health_check() -> Response:
    """
    Endpoint de health check que verifica dependencias reales (Redis y PostgreSQL).

    **Returns:**
        JSON con el estado de la aplicación y sus dependencias.
        HTTP 200 si todo está OK, HTTP 503 si alguna dependencia falla.
    """
    async for db in get_db():
        report = await full_health_report(db)

    overall_status = report["status"]
    status_code = 200 if overall_status == "ok" else 503

    return Response(
        content=json.dumps(report),
        status_code=status_code,
        media_type="application/json",
    )


@app.get("/metrics", include_in_schema=False)
def metrics() -> Response:
    """
    Endpoint que expone las métricas en formato Prometheus.
    Consulta la DB para actualizar los gauges antes de responder.

    **Returns:**
        Métricas en formato texto plano compatible con Prometheus.
    """
    from src.core.database import get_sync_worker_db
    from src.services.metrics_service import refresh_job_status_metrics

    for db in get_sync_worker_db():
        refresh_job_status_metrics(db)

    return Response(
        content=generate_latest(REGISTRY),
        media_type=CONTENT_TYPE_LATEST,
    )
