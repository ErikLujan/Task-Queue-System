"""Unit tests for src.services.audit_service.log_action."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.services.audit_service import log_action


class TestLogAction:
    """Tests for the audit log action function."""

    @pytest.mark.asyncio
    async def test_log_action_success(self) -> None:
        """A successful log_action should add, commit, and log debug."""
        mock_db = MagicMock()
        mock_db.commit = AsyncMock()

        with patch("src.services.audit_service.logger.debug") as mock_debug:
            await log_action(
                db=mock_db,
                action="enqueue_job",
                resource="job",
                resource_id="job-123",
                user_id="user-456",
                ip_address="127.0.0.1",
                user_agent="test-agent",
                extra={"key": "value"},
            )

        mock_db.add.assert_called_once()
        mock_db.commit.assert_awaited_once()
        mock_debug.assert_called_once()

        # Verify the AuditLog instance was created with correct fields
        added_obj = mock_db.add.call_args[0][0]
        assert added_obj.action == "enqueue_job"
        assert added_obj.resource == "job"
        assert added_obj.resource_id == "job-123"
        assert added_obj.user_id == "user-456"
        assert added_obj.ip_address == "127.0.0.1"
        assert added_obj.user_agent == "test-agent"
        assert added_obj.extra == {"key": "value"}

    @pytest.mark.asyncio
    async def test_log_action_rollback_on_exception(self) -> None:
        """On exception, rollback should be called and warning logged."""
        mock_db = MagicMock()
        mock_db.add.side_effect = Exception("db error")
        mock_db.rollback = AsyncMock()

        with patch("src.services.audit_service.logger.warning") as mock_warning:
            await log_action(
                db=mock_db,
                action="register",
                resource="user",
                user_id="user-1",
            )

        mock_db.rollback.assert_awaited_once()
        mock_warning.assert_called_once()

    @pytest.mark.asyncio
    async def test_log_action_minimal_args(self) -> None:
        """log_action should work with only required args."""
        mock_db = MagicMock()
        mock_db.commit = AsyncMock()

        with patch("src.services.audit_service.logger.debug"):
            await log_action(
                db=mock_db,
                action="login",
                resource="user",
            )

        mock_db.add.assert_called_once()
        mock_db.commit.assert_awaited_once()

        added_obj = mock_db.add.call_args[0][0]
        assert added_obj.action == "login"
        assert added_obj.resource == "user"
        assert added_obj.user_id is None
        assert added_obj.resource_id is None
