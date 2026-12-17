"""Integration tests for src.tasks.email_tasks.send_email Celery task."""

from __future__ import annotations

import uuid

import pytest

from src.core.database import SyncSessionLocal
from src.models.job import Job, JobStatus, JobType
from src.tasks.email_tasks import send_email


def _create_email_job(session, priority: int = 5) -> uuid.UUID:
    """Helper to persist a pending email job and return its id."""
    job_id = uuid.uuid4()
    job = Job(
        id=job_id,
        job_type=JobType.EMAIL.value,
        status=JobStatus.PENDING.value,
        priority=priority,
        payload={
            "recipient": "test@example.com",
            "subject": "Test Subject",
            "body": "Test body",
            "priority": priority,
        },
    )
    session.add(job)
    session.commit()
    session.refresh(job)
    return job_id


def _get_job_status(session, job_id: uuid.UUID) -> str:
    """Return the current status of a job."""
    job = session.get(Job, job_id)
    return job.status if job else "not_found"


class TestSendEmailTask:
    """Tests for the send_email Celery task."""

    def test_send_email_marks_job_success(self) -> None:
        """A valid email job should transition to success with a result."""
        session = SyncSessionLocal()
        try:
            job_id = _create_email_job(session)

            result = send_email.run(
                str(job_id),
                {"recipient": "test@example.com", "subject": "Test", "body": "Body"},
            )

            assert result is not None
            assert result["status"] == "sent"

            status = _get_job_status(session, job_id)
            assert status == JobStatus.SUCCESS.value

            job = session.get(Job, job_id)
            assert job.result is not None
            assert job.result["status"] == "sent"
            assert job.error_message is None
        finally:
            session.close()

    def test_send_email_marks_job_running_on_missing_fields(self) -> None:
        """A payload missing required fields should raise an exception."""
        session = SyncSessionLocal()
        try:
            job_id = _create_email_job(session)

            with pytest.raises(Exception):
                send_email.run(
                    str(job_id), {"recipient": "test@example.com"}
                )  # missing subject/body

            # With .run() (no Celery worker), on_failure hook doesn't fire,
            # so the job stays in PENDING/RUNNING state (never SUCCESS).
            status = _get_job_status(session, job_id)
            assert status != JobStatus.SUCCESS.value
        finally:
            session.close()

    def test_send_email_nonexistent_job_raises(self) -> None:
        """A task for a non-existent job should raise TaskNotFoundError."""
        from src.core.exceptions import TaskNotFoundError

        with pytest.raises(TaskNotFoundError):
            send_email.run(
                str(uuid.uuid4()), {"recipient": "a@b.com", "subject": "s", "body": "b"}
            )
