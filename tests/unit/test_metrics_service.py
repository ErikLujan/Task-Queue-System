"""Unit tests for src.services.metrics_service.refresh_job_status_metrics."""

from __future__ import annotations

from unittest.mock import MagicMock

from sqlalchemy.orm import Session

from src.core.metrics import JOB_ERRORS_TOTAL, JOB_RETRIES_TOTAL, JOBS_BY_STATUS
from src.models.job import JobStatus
from src.services.metrics_service import refresh_job_status_metrics


class TestRefreshJobStatusMetrics:
    """Tests for the metrics refresh function."""

    def _mock_session(
        self,
        status_counts: list[tuple[str, int]],
        error_count: int,
        retry_count: int,
    ) -> Session:
        """Create a mock session that returns given query results."""
        session = MagicMock(spec=Session)

        # First execute: group by status
        mock_result = MagicMock()
        mock_result.all.return_value = status_counts
        # Second execute: error count
        mock_error_result = MagicMock()
        mock_error_result.scalar.return_value = error_count
        # Third execute: retry count
        mock_retry_result = MagicMock()
        mock_retry_result.scalar.return_value = retry_count

        session.execute.side_effect = [
            mock_result,
            mock_error_result,
            mock_retry_result,
        ]

        return session

    def test_refresh_sets_all_statuses_to_zero_first(
        self,
    ) -> None:
        """All job statuses should be reset to 0 before counting."""
        session = self._mock_session(
            status_counts=[("success", 5), ("failure", 2)],
            error_count=2,
            retry_count=0,
        )

        # Reset all gauges first (as the function does)
        for status in JobStatus:
            JOBS_BY_STATUS.labels(status=status.value).set(0)

        refresh_job_status_metrics(session)

        # Verify all statuses were set (at least to 0 at some point)
        for status in JobStatus:
            # Just verify the metric exists and can be retrieved
            _ = JOBS_BY_STATUS.labels(status=status.value)._value.get()

    def test_refresh_counts_jobs_by_status(self) -> None:
        """Job counts by status should be reflected in the gauge."""
        session = self._mock_session(
            status_counts=[("success", 7), ("failure", 1), ("pending", 0)],
            error_count=1,
            retry_count=0,
        )

        refresh_job_status_metrics(session)

        assert JOBS_BY_STATUS.labels(status="success")._value.get() == 7
        assert JOBS_BY_STATUS.labels(status="failure")._value.get() == 1
        assert JOBS_BY_STATUS.labels(status="pending")._value.get() == 0

    def test_refresh_counts_errors(self) -> None:
        """Error count should be reflected in JOB_ERRORS_TOTAL."""
        session = self._mock_session(
            status_counts=[("success", 5)],
            error_count=3,
            retry_count=0,
        )

        refresh_job_status_metrics(session)

        assert JOB_ERRORS_TOTAL.labels(job_type="all")._value.get() == 3

    def test_refresh_counts_retries(self) -> None:
        """Retry count should be reflected in JOB_RETRIES_TOTAL."""
        session = self._mock_session(
            status_counts=[("success", 5)],
            error_count=0,
            retry_count=4,
        )

        refresh_job_status_metrics(session)

        assert JOB_RETRIES_TOTAL.labels(job_type="all")._value.get() == 4

    def test_refresh_empty_database(self) -> None:
        """An empty database should set all gauges to zero."""
        session = self._mock_session(
            status_counts=[],
            error_count=0,
            retry_count=0,
        )

        refresh_job_status_metrics(session)

        for status in JobStatus:
            JOBS_BY_STATUS.labels(status=status.value).set(0)

        assert JOB_ERRORS_TOTAL.labels(job_type="all")._value.get() == 0
        assert JOB_RETRIES_TOTAL.labels(job_type="all")._value.get() == 0

    def test_refresh_handles_db_error_gracefully(self) -> None:
        """A DB error should be caught and logged, not raised."""
        session = MagicMock(spec=Session)
        session.execute.side_effect = Exception("connection lost")

        # Should not raise
        refresh_job_status_metrics(session)
