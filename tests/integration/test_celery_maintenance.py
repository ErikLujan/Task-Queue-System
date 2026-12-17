"""Integration tests for maintenance Celery tasks (cleanup, refresh_metrics)."""

from __future__ import annotations

import os
import time
from pathlib import Path

from src.core.config import settings
from src.tasks.report_tasks import cleanup_tmp_files


class TestCleanupTmpFiles:
    """Tests for the cleanup_tmp_files periodic task."""

    def test_cleanup_removes_old_uploads_and_outputs(self, tmp_path: Path) -> None:
        """Files older than 24h in uploads/outputs should be deleted."""
        upload_dir = tmp_path / "uploads"
        output_dir = tmp_path / "outputs"
        upload_dir.mkdir(parents=True, exist_ok=True)
        output_dir.mkdir(parents=True, exist_ok=True)

        # Monkeypatch settings to point to temp dirs
        orig_upload = settings.tmp_upload_dir
        orig_output = settings.tmp_output_dir
        settings.tmp_upload_dir = str(upload_dir)
        settings.tmp_output_dir = str(output_dir)

        try:
            old_upload = upload_dir / "old.jpg"
            old_upload.write_bytes(b"old")
            old_time = time.time() - (48 * 3600)
            os.utime(old_upload, (old_time, old_time))

            new_upload = upload_dir / "new.jpg"
            new_upload.write_bytes(b"new")

            old_output = output_dir / "old.csv"
            old_output.write_text("old")
            os.utime(old_output, (old_time, old_time))

            result = cleanup_tmp_files()

            assert result["uploads_deleted"] == 1
            assert result["outputs_deleted"] == 1
            assert not old_upload.exists()
            assert new_upload.exists()
            assert not old_output.exists()
        finally:
            settings.tmp_upload_dir = orig_upload
            settings.tmp_output_dir = orig_output

    def test_cleanup_removes_nothing_when_all_recent(self, tmp_path: Path) -> None:
        """No files should be removed when all are within threshold."""
        upload_dir = tmp_path / "uploads"
        output_dir = tmp_path / "outputs"
        upload_dir.mkdir(parents=True, exist_ok=True)
        output_dir.mkdir(parents=True, exist_ok=True)

        orig_upload = settings.tmp_upload_dir
        orig_output = settings.tmp_output_dir
        settings.tmp_upload_dir = str(upload_dir)
        settings.tmp_output_dir = str(output_dir)

        try:
            f1 = upload_dir / "recent.jpg"
            f1.write_bytes(b"new")
            f2 = output_dir / "recent.csv"
            f2.write_text("new")

            result = cleanup_tmp_files()

            assert result["uploads_deleted"] == 0
            assert result["outputs_deleted"] == 0
            assert f1.exists()
            assert f2.exists()
        finally:
            settings.tmp_upload_dir = orig_upload
            settings.tmp_output_dir = orig_output


class TestRefreshMetrics:
    """Tests for the refresh_metrics periodic task."""

    def test_refresh_metrics_updates_gauges(self) -> None:
        """refresh_metrics should query DB and update Prometheus gauges."""
        from src.core.database import SyncSessionLocal
        from src.models.job import Job, JobStatus, JobType

        session = SyncSessionLocal()
        try:
            # Create a job in the DB
            job_id = __import__("uuid").uuid4()
            job = Job(
                id=job_id,
                job_type=JobType.EMAIL.value,
                status=JobStatus.SUCCESS.value,
                priority=5,
                payload={"recipient": "a@b.com", "subject": "s", "body": "b"},
            )
            session.add(job)
            session.commit()

            # Call refresh_metrics directly (it's a sync task)
            from src.tasks.report_tasks import refresh_metrics

            result = refresh_metrics()
            assert result == {"status": "metrics_refreshed"}

            # Verify gauges were updated
            from src.core.metrics import JOBS_BY_STATUS

            assert JOBS_BY_STATUS.labels(status="success")._value.get() >= 1
        finally:
            # Clean up
            session.execute(
                __import__("sqlalchemy").delete(Job).where(Job.id == job_id)
            )
            session.commit()
            session.close()
