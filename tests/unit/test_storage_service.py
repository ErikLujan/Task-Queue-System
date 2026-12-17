"""Unit tests for src.services.storage_service."""

from __future__ import annotations

from pathlib import Path

import pytest

from src.core.exceptions import SecurityError, ValidationError
from src.services.storage_service import cleanup_directory, delete_file, save_upload


class TestSaveUpload:
    """Tests for save_upload."""

    def test_save_upload_moves_file_to_uploads_dir(
        self, tmp_dirs: tuple[Path, Path]
    ) -> None:
        """A valid image file should be moved to the uploads directory."""
        upload_dir, _ = tmp_dirs
        source = upload_dir / "original.jpg"
        source.write_bytes(b"\xff\xd8\xff\xe0fake-jpeg")

        result = save_upload(source, ["image/jpeg"])

        assert not source.exists()  # moved away
        assert result.exists()
        assert result.parent == upload_dir
        assert result.suffix == ".jpg"

    def test_save_upload_invalid_content_type_raises(
        self, tmp_dirs: tuple[Path, Path]
    ) -> None:
        """An unsupported MIME type should raise ValidationError."""
        upload_dir, _ = tmp_dirs
        source = upload_dir / "bad.txt"
        source.write_bytes(b"not an image")

        with pytest.raises(ValidationError):
            save_upload(source, ["image/jpeg", "image/png"])

    def test_save_upload_nonexistent_file_raises(
        self, tmp_dirs: tuple[Path, Path]
    ) -> None:
        """A missing source file should raise ValidationError."""
        upload_dir, _ = tmp_dirs
        missing = upload_dir / "does_not_exist.jpg"

        with pytest.raises(ValidationError):
            save_upload(missing, ["image/jpeg"])


class TestDeleteFile:
    """Tests for delete_file."""

    def test_delete_file_removes_file_from_uploads(
        self, tmp_dirs: tuple[Path, Path]
    ) -> None:
        """A file inside uploads should be deleted successfully."""
        upload_dir, _ = tmp_dirs
        target = upload_dir / "to_delete.jpg"
        target.write_bytes(b"data")

        delete_file(target)

        assert not target.exists()

    def test_delete_file_removes_file_from_outputs(
        self, tmp_dirs: tuple[Path, Path]
    ) -> None:
        """A file inside outputs should be deleted successfully."""
        _, output_dir = tmp_dirs
        target = output_dir / "report.csv"
        target.write_text("id,value\n1,100")

        delete_file(target)

        assert not target.exists()

    def test_delete_file_path_traversal_raises(
        self, tmp_dirs: tuple[Path, Path]
    ) -> None:
        """A path outside allowed directories should raise SecurityError."""
        upload_dir, _ = tmp_dirs
        evil_path = upload_dir.parent / "etc" / "passwd"

        with pytest.raises(SecurityError):
            delete_file(evil_path)

    def test_delete_file_missing_ok(self, tmp_dirs: tuple[Path, Path]) -> None:
        """Deleting a non-existent file should not raise (missing_ok=True)."""
        upload_dir, _ = tmp_dirs
        missing = upload_dir / "ghost.jpg"

        # Should not raise
        delete_file(missing)


class TestCleanupDirectory:
    """Tests for cleanup_directory."""

    def test_cleanup_removes_old_files(self, tmp_dirs: tuple[Path, Path]) -> None:
        """Files older than the threshold should be removed."""
        upload_dir, _ = tmp_dirs
        old_file = upload_dir / "old.jpg"
        old_file.write_bytes(b"old")
        # Set mtime to 48 hours ago
        import os
        import time

        old_time = time.time() - (48 * 3600)
        os.utime(old_file, (old_time, old_time))

        new_file = upload_dir / "new.jpg"
        new_file.write_bytes(b"new")

        deleted = cleanup_directory(upload_dir, older_than_hours=24)

        assert deleted == 1
        assert not old_file.exists()
        assert new_file.exists()

    def test_cleanup_removes_nothing_when_all_recent(
        self, tmp_dirs: tuple[Path, Path]
    ) -> None:
        """No files should be removed when all are within the threshold."""
        upload_dir, _ = tmp_dirs
        f1 = upload_dir / "a.jpg"
        f2 = upload_dir / "b.jpg"
        f1.write_bytes(b"a")
        f2.write_bytes(b"b")

        deleted = cleanup_directory(upload_dir, older_than_hours=24)

        assert deleted == 0
        assert f1.exists()
        assert f2.exists()

    def test_cleanup_empty_directory(self, tmp_dirs: tuple[Path, Path]) -> None:
        """An empty directory should return 0."""
        upload_dir, _ = tmp_dirs

        deleted = cleanup_directory(upload_dir, older_than_hours=24)

        assert deleted == 0

    def test_cleanup_nonexistent_directory_raises(self) -> None:
        """A non-existent directory should raise FileNotFoundError."""
        with pytest.raises(FileNotFoundError):
            cleanup_directory(Path("/nonexistent/dir"), older_than_hours=24)
