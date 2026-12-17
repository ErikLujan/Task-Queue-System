"""Unit tests for src.tasks.image_tasks image processing operations."""

from __future__ import annotations

from pathlib import Path

import pytest
from PIL import Image

from src.core.exceptions import ValidationError
from src.tasks.image_tasks import (
    _apply_compress,
    _apply_flip,
    _apply_grayscale,
    _apply_rotate,
    _apply_resize,
)


class TestImageOperationHandlers:
    """Tests for individual image operation handlers."""

    def test_apply_grayscale(self) -> None:
        """grayscale should convert image to L mode."""
        img = Image.new("RGB", (10, 10), color="red")
        result = _apply_grayscale(img)
        assert result.mode == "L"

    def test_apply_flip(self) -> None:
        """flip should flip image horizontally."""
        img = Image.new("RGB", (10, 10), color="red")
        result = _apply_flip(img)
        assert result.mode == "RGB"
        assert result.size == (10, 10)

    def test_apply_rotate_90(self) -> None:
        """rotate 90 should rotate image."""
        img = Image.new("RGB", (10, 20), color="blue")
        result = _apply_rotate(img, degrees=90)
        assert result.size == (20, 10)

    def test_apply_rotate_180(self) -> None:
        """rotate 180 should rotate image."""
        img = Image.new("RGB", (10, 20), color="blue")
        result = _apply_rotate(img, degrees=180)
        assert result.size == (10, 20)

    def test_apply_rotate_270(self) -> None:
        """rotate 270 should rotate image."""
        img = Image.new("RGB", (10, 20), color="blue")
        result = _apply_rotate(img, degrees=270)
        assert result.size == (20, 10)

    def test_apply_rotate_invalid_degrees(self) -> None:
        """rotate with invalid degrees should raise ValidationError."""
        from src.core.exceptions import ValidationError

        img = Image.new("RGB", (10, 10), color="red")
        with pytest.raises(ValidationError):
            _apply_rotate(img, degrees=45)

    def test_apply_resize(self) -> None:
        """resize should change image dimensions."""
        img = Image.new("RGB", (100, 100), color="green")
        result = _apply_resize(img, width=200, height=300)
        assert result.size == (200, 300)

    def test_apply_resize_default(self) -> None:
        """resize with no args should use defaults."""
        img = Image.new("RGB", (100, 100), color="green")
        result = _apply_resize(img)
        assert result.size == (800, 600)

    def test_apply_compress(self) -> None:
        """compress should return image unchanged."""
        img = Image.new("RGB", (10, 10), color="red")
        result = _apply_compress(img)
        assert result is img


class TestProcessImageTask:
    """Tests for process_image Celery task."""

    def test_process_image_full_flow(self, tmp_path: Path) -> None:
        """process_image should apply operations and save output."""
        from src.core.config import settings
        from src.core.database import SyncSessionLocal
        from src.models.job import Job, JobStatus, JobType
        import uuid

        # Setup temp directories
        upload_dir = tmp_path / "uploads"
        output_dir = tmp_path / "outputs"
        upload_dir.mkdir(parents=True, exist_ok=True)
        output_dir.mkdir(parents=True, exist_ok=True)

        orig_upload = settings.tmp_upload_dir
        orig_output = settings.tmp_output_dir
        settings.tmp_upload_dir = str(upload_dir)
        settings.tmp_output_dir = str(output_dir)

        try:
            # Create a valid test image
            img = Image.new("RGB", (100, 100), color="red")
            source_path = upload_dir / "test_image.jpg"
            img.save(source_path, "JPEG")

            # Create a job in DB
            session = SyncSessionLocal()
            job_id = uuid.uuid4()
            job = Job(
                id=job_id,
                job_type=JobType.IMAGE.value,
                status=JobStatus.PENDING.value,
                priority=5,
                payload={
                    "filename": "test_image.jpg",
                    "operations": ["grayscale"],
                    "output_format": "jpeg",
                },
            )
            session.add(job)
            session.commit()
            session.refresh(job)

            try:
                from src.tasks.image_tasks import process_image

                result = process_image.run(
                    str(job_id),
                    {
                        "filename": "test_image.jpg",
                        "operations": ["grayscale"],
                        "output_format": "jpeg",
                    },
                )

                assert result is not None
                assert result["job_id"] == str(job_id)
                assert "output_path" in result

                # Use a fresh session to read the updated status
                read_session = SyncSessionLocal()
                try:
                    status = read_session.get(Job, job_id).status
                    assert status == JobStatus.SUCCESS.value
                finally:
                    read_session.close()
            finally:
                session.close()
            # Cleanup the test image
            source_path.unlink(missing_ok=True)
        finally:
            settings.tmp_upload_dir = orig_upload
            settings.tmp_output_dir = orig_output

    def test_process_image_missing_file_raises(self) -> None:
        """process_image with missing source file should raise ValidationError."""
        from src.core.config import settings
        from src.core.database import SyncSessionLocal
        from src.models.job import Job, JobStatus, JobType
        import uuid
        import tempfile

        # Create a job in DB so _update_job_state doesn't fail first
        session = SyncSessionLocal()
        job_id = uuid.uuid4()
        job = Job(
            id=job_id,
            job_type=JobType.IMAGE.value,
            status=JobStatus.PENDING.value,
            priority=5,
            payload={
                "filename": "missing.jpg",
                "operations": ["grayscale"],
                "output_format": "jpeg",
            },
        )
        session.add(job)
        session.commit()
        session.close()

        # Use a temp dir with no image file
        orig_upload = settings.tmp_upload_dir
        settings.tmp_upload_dir = str(tempfile.mkdtemp())

        try:
            from src.tasks.image_tasks import process_image

            with pytest.raises(ValidationError):
                process_image.run(
                    str(job_id),
                    {
                        "filename": "missing.jpg",
                        "operations": ["grayscale"],
                        "output_format": "jpeg",
                    },
                )
        finally:
            settings.tmp_upload_dir = orig_upload
