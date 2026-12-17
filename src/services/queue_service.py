"""Servicio de encolado y actualización de estado de jobs."""

import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from src.core.exceptions import TaskEnqueueError, TaskNotFoundError
from src.core.logging import get_logger
from src.models.job import Job, JobStatus, JobType
from src.schemas.task_payload import (
    EmailTaskPayload,
    ImageTaskPayload,
    ReportTaskPayload,
)
from src.workers.celery_app import celery_app

logger = get_logger(__name__)

# Mapeo de JobType a nombre de tarea Celery — evita que haya strings sueltos
_TASK_NAME_MAP: dict[JobType, str] = {
    JobType.EMAIL: "src.tasks.email_tasks.send_email",
    JobType.IMAGE: "src.tasks.image_tasks.process_image",
    JobType.REPORT: "src.tasks.report_tasks.generate_report",
}

PayloadType = EmailTaskPayload | ImageTaskPayload | ReportTaskPayload


async def enqueue_job(db: AsyncSession, job_type: JobType, payload: PayloadType) -> Job:
    """
    Persiste un job en la base de datos y lo encola en Celery.
    Primero commitea el job para que sea visible al worker, luego envía a Celery.
    Si Celery falla, marca el job como FAILURE.

    **Args:**
        db: Sesión activa de SQLAlchemy AsyncSession.
        job_type: Tipo de tarea a ejecutar.
        payload: Schema validado con los datos de la tarea.

    **Returns:**
        Instancia del Job persistido con su ID asignado.

    **Raises:**
        TaskEnqueueError: Si Celery no puede recibir la tarea.
    """
    # Normalizamos a instancia de JobType por si llega como string
    if isinstance(job_type, str):
        job_type = JobType(job_type)

    priority = payload.priority if hasattr(payload, "priority") else 5

    job = Job(
        job_type=job_type.value,
        status=JobStatus.PENDING.value,
        priority=priority,
        payload=payload.model_dump(),
    )
    db.add(job)
    await db.commit()  # Commit ANTES de enviar a Celery - job visible al worker
    await db.refresh(job)

    try:
        task_name = _TASK_NAME_MAP[job_type]
        celery_task = celery_app.send_task(
            task_name,
            kwargs={"job_id": str(job.id), "payload": payload.model_dump()},
            queue=job_type.value + "s",
            priority=priority,
        )
        job.celery_task_id = celery_task.id
        await db.commit()  # Commit con celery_task_id

        logger.info("job_enqueued", job_id=str(job.id), task_id=celery_task.id)
        return job

    except Exception as exc:
        # Si falla Celery, marcar job como FAILURE
        job.status = JobStatus.FAILURE.value
        job.error_message = f"Error al encolar en Celery: {exc}"
        await db.commit()
        logger.error(
            "enqueue_failed", job_type=job_type, job_id=str(job.id), error=str(exc)
        )
        raise TaskEnqueueError(f"No se pudo encolar la tarea: {exc}") from exc


async def get_job(db: AsyncSession, job_id: uuid.UUID) -> Job:
    """
    Recupera un job por su ID.

    **Args:**
        db: Sesión activa de SQLAlchemy AsyncSession.
        job_id: UUID del job a buscar.

    **Returns:**
        Instancia del Job encontrado.

    **Raises:**
        TaskNotFoundError: Si no existe un job con ese ID.
    """
    job = await db.get(Job, job_id)
    if not job:
        raise TaskNotFoundError(f"Job no encontrado: {job_id}")
    return job


async def update_job_status(
    db: AsyncSession,
    job_id: uuid.UUID,
    status: JobStatus,
    result: dict[str, Any] | None = None,
    error_message: str | None = None,
) -> Job:
    """
    Actualiza el estado de un job y opcionalmente su resultado o mensaje de error.

    **Args:**
        db: Sesión activa de SQLAlchemy AsyncSession.
        job_id: UUID del job a actualizar.
        status: Nuevo estado del job.
        result: Diccionario con el resultado si la tarea fue exitosa.
        error_message: Descripción del error si la tarea falló.

    **Returns:**
        Instancia del Job con el estado actualizado.

    **Raises:**
        TaskNotFoundError: Si no existe un job con ese ID.
    """
    job = await get_job(db, job_id)
    job.status = status

    if result is not None:
        job.result = result
    if error_message is not None:
        job.error_message = error_message

    await db.commit()
    logger.info("job_status_updated", job_id=str(job_id), new_status=status)
    return job


def update_job_status_sync(
    db: Session,
    job_id: uuid.UUID,
    status: JobStatus,
    result: dict[str, Any] | None = None,
    error_message: str | None = None,
) -> Job:
    """
    Versión síncrona de update_job_status para workers Celery.

    **Args:**
        db: Sesión activa de SQLAlchemy Session (síncrona).
        job_id: UUID del job a actualizar.
        status: Nuevo estado del job.
        result: Diccionario con el resultado si la tarea fue exitosa.
        error_message: Descripción del error si la tarea falló.

    **Returns:**
        Instancia del Job con el estado actualizado.

    **Raises:**
        TaskNotFoundError: Si no existe un job con ese ID.
    """
    job = db.get(Job, job_id)
    if not job:
        raise TaskNotFoundError(f"Job no encontrado: {job_id}")

    job.status = status

    if result is not None:
        job.result = result
    if error_message is not None:
        job.error_message = error_message

    db.commit()
    logger.info("job_status_updated", job_id=str(job_id), new_status=status)
    return job
