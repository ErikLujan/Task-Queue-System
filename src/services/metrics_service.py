"""Actualización de gauges de Prometheus a partir del estado de los jobs."""

from sqlalchemy import select, func
from sqlalchemy.orm import Session
from src.core.metrics import JOBS_BY_STATUS, JOB_ERRORS_TOTAL, JOB_RETRIES_TOTAL
from src.core.logging import get_logger
from src.models.job import Job, JobStatus

logger = get_logger(__name__)


def refresh_job_status_metrics(db: Session) -> None:
    """
    Consulta la DB y actualiza los gauges de jobs por estado.
    Se invoca desde el endpoint `/metrics` y desde la tarea periódica de Celery Beat.

    **Args:**
        db: Sesión activa de SQLAlchemy Session (síncrona).
    """
    try:
        result = db.execute(select(Job.status, func.count(Job.id)).group_by(Job.status))
        results = result.all()

        # Casos exitosos (status = "success")
        for status in JobStatus:
            JOBS_BY_STATUS.labels(status=status.value).set(0)

        for status, count in results:
            gauge = JOBS_BY_STATUS.labels(status=JobStatus(status).value)
            gauge.set(count)

        # Casos de jobs erroneas (status = "failure")
        error_result = db.execute(
            select(func.count(Job.id)).where(Job.status == JobStatus.FAILURE.value)
        )
        error_count = error_result.scalar() or 0
        JOB_ERRORS_TOTAL.labels(job_type="all")._value.set(error_count)

        # Casos en los que hay reintentos (status = "retrying")
        retry_result = db.execute(select(func.sum(Job.retry_count)))
        retry_count = retry_result.scalar() or 0
        JOB_RETRIES_TOTAL.labels(job_type="all")._value.set(retry_count)

        logger.debug("job_status_metrics_refreshed")

    except Exception as exc:
        logger.warning("job_status_metrics_failed", error=str(exc))
