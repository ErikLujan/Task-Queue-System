"""Endpoints HTTP para encolar jobs y consultar su estado."""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.database import get_db
from src.core.exceptions import (
    TaskEnqueueError,
    TaskNotFoundError,
    SecurityError,
    ValidationError,
)
from src.core.logging import get_logger
from src.core.rate_limiter import limiter
from src.models.job import JobType
from src.models.user import User
from src.api.auth_dependencies import require_user
from src.schemas.job import JobResponse, JobDetailResponse
from src.schemas.task_payload import (
    EmailTaskPayload,
    ImageTaskPayload,
    ReportTaskPayload,
)
from src.services.queue_service import enqueue_job, get_job
from src.services.audit_service import log_action
from src.utils.validators import validate_uuid
from src.api.dependencies import verify_host

logger = get_logger(__name__)

router = APIRouter(prefix="/jobs", tags=["jobs"])


async def _handle_enqueue(
    db: AsyncSession,
    job_type: JobType,
    payload: EmailTaskPayload | ImageTaskPayload | ReportTaskPayload,
) -> JobResponse:
    """
    Lógica común de encolado compartida por todos los endpoints de creación.

    **Args:**
        db: Sesión activa de SQLAlchemy AsyncSession.
        job_type: Tipo de job a encolar.
        payload: Payload validado del job.

    **Returns:**
        Schema de respuesta con los datos del job creado.

    **Raises:**
        HTTPException 400: Si el payload contiene datos inválidos o inseguros.
        HTTPException 503: Si no se puede conectar con el broker de Celery.
    """
    try:
        job = await enqueue_job(db, job_type, payload)
        return JobResponse.model_validate(job)
    except (ValidationError, SecurityError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    except TaskEnqueueError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        )


async def _log_enqueue(
    request: Request,
    db: AsyncSession,
    response: JobResponse,
    current_user: User,
    extra: dict[str, Any],
) -> None:
    """
    Registra en auditoría el encolado de un job con el contexto del request.

    **Args:**
        request: Request HTTP del que se obtienen IP y User-Agent.
        db: Sesión activa de SQLAlchemy AsyncSession.
        response: Job creado, del que se toma el ID.
        current_user: Usuario autenticado que solicitó el job.
        extra: Datos adicionales del payload relevantes para la auditoría.
    """
    client_host = request.client.host if request.client else "unknown"
    await log_action(
        db=db,
        action="enqueue_job",
        resource="job",
        resource_id=str(response.id),
        user_id=str(current_user.id),
        ip_address=client_host,
        user_agent=request.headers.get("user-agent"),
        extra=extra,
    )


@router.post(
    "/email",
    response_model=JobResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Encolar tarea de envío de email",
)
@limiter.limit("10/minute")
async def enqueue_email(
    request: Request,
    payload: EmailTaskPayload,
    db: AsyncSession = Depends(get_db),
    _host: str = Depends(verify_host),
    current_user: User = Depends(require_user),
) -> JobResponse:
    """
    Recibe un payload de email, lo valida y lo encola para procesamiento asíncrono.

    **Args:**
        request: Request HTTP — requerido por slowapi para identificar el cliente.
        payload: Datos del email a enviar (destinatario, asunto, cuerpo).
        db: Sesión de DB inyectada por FastAPI.
        current_user: Usuario autenticado inyectado por require_user.

    **Returns:**
        Job creado con status 202 Accepted.
    """
    logger.info("email_job_requested", recipient=payload.recipient)
    response = await _handle_enqueue(db, JobType.EMAIL, payload)

    await _log_enqueue(
        request,
        db,
        response,
        current_user,
        {"job_type": "email", "recipient": payload.recipient},
    )

    return response


@router.post(
    "/image",
    response_model=JobResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Encolar tarea de procesamiento de imagen",
)
@limiter.limit("20/minute")
async def enqueue_image(
    request: Request,
    payload: ImageTaskPayload,
    db: AsyncSession = Depends(get_db),
    _host: str = Depends(verify_host),
    current_user: User = Depends(require_user),
) -> JobResponse:
    """
    Recibe un payload de imagen, lo valida y lo encola para procesamiento asíncrono.

    **Args:**
        request: Request HTTP — requerido por slowapi para identificar el cliente.
        payload: Datos de la imagen a procesar (nombre, operaciones, formato).
        db: Sesión de DB inyectada por FastAPI.
        current_user: Usuario autenticado inyectado por require_user.

    **Returns:**
        Job creado con status 202 Accepted.
    """
    logger.info("image_job_requested", filename=payload.filename)
    response = await _handle_enqueue(db, JobType.IMAGE, payload)

    await _log_enqueue(
        request,
        db,
        response,
        current_user,
        {"job_type": "image", "filename": payload.filename},
    )

    return response


@router.post(
    "/report",
    response_model=JobResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Encolar tarea de generación de reporte",
)
@limiter.limit("5/minute")
async def enqueue_report(
    request: Request,
    payload: ReportTaskPayload,
    db: AsyncSession = Depends(get_db),
    _host: str = Depends(verify_host),
    current_user: User = Depends(require_user),
) -> JobResponse:
    """
    Recibe un payload de reporte, lo valida y lo encola para procesamiento asíncrono.

    **Args:**
        request: Request HTTP — requerido por slowapi para identificar el cliente.
        payload: Datos del reporte a generar (tipo, dataset, filtros).
        db: Sesión de DB inyectada por FastAPI.
        current_user: Usuario autenticado inyectado por require_user.

    **Returns:**
        Job creado con status 202 Accepted.
    """
    logger.info("report_job_requested", dataset_id=payload.dataset_id)
    response = await _handle_enqueue(db, JobType.REPORT, payload)

    await _log_enqueue(
        request,
        db,
        response,
        current_user,
        {"job_type": "report", "dataset_id": payload.dataset_id},
    )

    return response


@router.get(
    "/{job_id}",
    response_model=JobResponse,
    summary="Consultar estado de un job",
)
@limiter.limit("60/minute")
async def get_job_status(
    request: Request,
    job_id: str,
    db: AsyncSession = Depends(get_db),
    _host: str = Depends(verify_host),
    current_user: User = Depends(require_user),
) -> JobResponse:
    """
    Retorna el estado actual de un job dado su ID.

    **Args:**
        request: Request HTTP — requerido por slowapi para identificar el cliente.
        job_id: UUID del job a consultar.
        db: Sesión de DB inyectada por FastAPI.
        current_user: Usuario autenticado inyectado por require_user.

    **Returns:**
        Job con su estado actual.

    **Raises:**
        HTTPException 400: Si el job_id no tiene formato UUID válido.
        HTTPException 404: Si no existe un job con ese ID.
    """
    try:
        validated_id = validate_uuid(job_id)
    except ValidationError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    try:
        job = await get_job(db, validated_id)
        return JobResponse.model_validate(job)
    except TaskNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))


@router.get(
    "/{job_id}/detail",
    response_model=JobDetailResponse,
    summary="Consultar detalle completo de un job",
)
@limiter.limit("30/minute")
async def get_job_detail(
    request: Request,
    job_id: str,
    db: AsyncSession = Depends(get_db),
    _host: str = Depends(verify_host),
    current_user: User = Depends(require_user),
) -> JobDetailResponse:
    """
    Retorna el detalle completo de un job incluyendo payload y resultado.
    Endpoint de uso interno — expone más información que el endpoint de estado.

    **Args:**
        request: Request HTTP — requerido por slowapi para identificar el cliente.
        job_id: UUID del job a consultar.
        db: Sesión de DB inyectada por FastAPI.
        current_user: Usuario autenticado inyectado por require_user.

    **Returns:**
        Job con payload, resultado y estado completo.

    **Raises:**
        HTTPException 400: Si el job_id no tiene formato UUID válido.
        HTTPException 404: Si no existe un job con ese ID.
    """
    try:
        validated_id = validate_uuid(job_id)
    except ValidationError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    try:
        job = await get_job(db, validated_id)
        return JobDetailResponse.model_validate(job)
    except TaskNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
