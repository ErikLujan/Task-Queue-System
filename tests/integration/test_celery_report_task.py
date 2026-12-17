"""Integration tests for src.tasks.report_tasks Celery tasks."""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest

from src.core.database import SyncSessionLocal
from src.models.job import Job, JobStatus, JobType
from src.tasks.report_tasks import (
    _generate_csv,
    _generate_excel,
    _generate_pdf,
    generate_report,
    system_health_check,
)


def _create_report_job(session, report_type: str = "csv") -> uuid.UUID:
    """Helper to persist a pending report job and return its id."""
    job_id = uuid.uuid4()
    job = Job(
        id=job_id,
        job_type=JobType.REPORT.value,
        status=JobStatus.PENDING.value,
        priority=5,
        payload={
            "report_type": report_type,
            "dataset_id": "test_dataset",
            "filters": {},
        },
    )
    session.add(job)
    session.commit()
    session.refresh(job)
    return job_id


class TestGenerateReportTask:
    """Tests for the generate_report Celery task."""

    def test_generate_report_csv(self) -> None:
        """A CSV report job should generate a file and mark success."""
        session = SyncSessionLocal()
        try:
            job_id = _create_report_job(session, "csv")

            result = generate_report.run(
                str(job_id), {"report_type": "csv", "dataset_id": "ds1", "filters": {}}
            )

            assert result is not None
            assert "output_path" in result

            status = session.get(Job, job_id).status
            assert status == JobStatus.SUCCESS.value
        finally:
            session.close()

    def test_generate_report_pdf(self) -> None:
        """A PDF report job should generate a file and mark success."""
        session = SyncSessionLocal()
        try:
            job_id = _create_report_job(session, "pdf")

            result = generate_report.run(
                str(job_id), {"report_type": "pdf", "dataset_id": "ds2", "filters": {}}
            )

            assert result is not None
            assert "output_path" in result

            status = session.get(Job, job_id).status
            assert status == JobStatus.SUCCESS.value
        finally:
            session.close()

    def test_generate_report_excel(self) -> None:
        """An Excel report job should generate a file and mark success."""
        session = SyncSessionLocal()
        try:
            job_id = _create_report_job(session, "excel")

            result = generate_report.run(
                str(job_id),
                {"report_type": "excel", "dataset_id": "ds3", "filters": {}},
            )

            assert result is not None
            assert "output_path" in result

            status = session.get(Job, job_id).status
            assert status == JobStatus.SUCCESS.value
        finally:
            session.close()

    def test_generate_report_unsupported_format_raises(self) -> None:
        """An unsupported report type should raise ValidationError."""
        from src.core.exceptions import ValidationError

        session = SyncSessionLocal()
        try:
            job_id = _create_report_job(session, "xml")

            with pytest.raises(ValidationError):
                generate_report.run(
                    str(job_id),
                    {"report_type": "xml", "dataset_id": "ds", "filters": {}},
                )

            # With .run() (no Celery worker), on_failure hook doesn't fire,
            # so the job stays in RUNNING state set before the exception.
            status = session.get(Job, job_id).status
            assert status == JobStatus.RUNNING.value
        finally:
            session.close()


class TestReportHandlers:
    """Tests for the internal report generation handlers."""

    def test_generate_csv_creates_file(self) -> None:
        """_generate_csv should write a valid CSV file."""
        result = _generate_csv("job-1", "dataset-1", {})
        assert Path(result).exists()
        content = Path(result).read_text(encoding="utf-8")
        assert "dataset-1" in content
        assert "id,dataset,value" in content

    def test_generate_pdf_creates_file(self) -> None:
        """_generate_pdf should write a file."""
        result = _generate_pdf("job-1", "dataset-1", {})
        assert Path(result).exists()
        content = Path(result).read_bytes()
        assert b"dataset-1" in content

    def test_generate_excel_creates_file(self) -> None:
        """_generate_excel should write a file."""
        result = _generate_excel("job-1", "dataset-1", {})
        assert Path(result).exists()
        content = Path(result).read_bytes()
        assert b"dataset-1" in content


class TestSystemHealthCheck:
    """Tests for the system_health_check periodic task."""

    def test_system_health_check_returns_ok(self) -> None:
        """system_health_check should return a dict with redis status ok."""
        result = system_health_check()
        assert result == {"redis": {"status": "ok"}}
