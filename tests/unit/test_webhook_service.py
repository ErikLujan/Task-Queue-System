"""Unit tests for src.services.webhook_service.dispatch_webhook."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import httpx

from src.services.webhook_service import dispatch_webhook


class TestDispatchWebhookSuccess:
    """Tests for successful webhook dispatch."""

    def test_dispatch_200_returns_immediately(self) -> None:
        """A 200 response should return on first attempt without retries."""
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.raise_for_status = MagicMock()

        mock_client = MagicMock()
        mock_client.post.return_value = mock_response
        mock_client.__enter__ = MagicMock(return_value=mock_client)
        mock_client.__exit__ = MagicMock(return_value=False)

        with patch("httpx.Client", return_value=mock_client) as mock_client_cls:
            dispatch_webhook("https://example.com/webhook", {"job_id": "1"})

        mock_client_cls.assert_called_once_with(
            timeout=httpx.Timeout(10.0, connect=5.0)
        )
        mock_client.post.assert_called_once_with(
            "https://example.com/webhook",
            json={"job_id": "1"},
        )
        mock_response.raise_for_status.assert_called_once()


class TestDispatchWebhookRetries:
    """Tests for retry behavior on transient failures."""

    def test_timeout_retries_then_exhausts(self) -> None:
        """Three timeout attempts should exhaust retries and log error."""
        mock_client = MagicMock()
        mock_client.post.side_effect = httpx.TimeoutException("timeout")
        mock_client.__enter__ = MagicMock(return_value=mock_client)
        mock_client.__exit__ = MagicMock(return_value=False)

        with patch("httpx.Client", return_value=mock_client):
            dispatch_webhook("https://example.com/webhook", {"job_id": "1"})

        assert mock_client.post.call_count == 3

    def test_5xx_retries_then_exhausts(self) -> None:
        """5xx errors should retry all 3 attempts."""
        mock_response = MagicMock()
        mock_response.status_code = 500
        http_error = httpx.HTTPStatusError(
            "server error", request=MagicMock(), response=mock_response
        )

        mock_client = MagicMock()
        mock_client.post.side_effect = http_error
        mock_client.__enter__ = MagicMock(return_value=mock_client)
        mock_client.__exit__ = MagicMock(return_value=False)

        with patch("httpx.Client", return_value=mock_client):
            dispatch_webhook("https://example.com/webhook", {"job_id": "1"})

        assert mock_client.post.call_count == 3

    def test_4xx_does_not_retry(self) -> None:
        """4xx errors should stop retrying immediately."""
        mock_response = MagicMock()
        mock_response.status_code = 400
        http_error = httpx.HTTPStatusError(
            "client error", request=MagicMock(), response=mock_response
        )

        mock_client = MagicMock()
        mock_client.post.side_effect = http_error
        mock_client.__enter__ = MagicMock(return_value=mock_client)
        mock_client.__exit__ = MagicMock(return_value=False)

        with patch("httpx.Client", return_value=mock_client):
            dispatch_webhook("https://example.com/webhook", {"job_id": "1"})

        assert mock_client.post.call_count == 1

    def test_unexpected_exception_retries_then_exhausts(self) -> None:
        """Unexpected exceptions should retry all 3 attempts."""
        mock_client = MagicMock()
        mock_client.post.side_effect = RuntimeError("boom")
        mock_client.__enter__ = MagicMock(return_value=mock_client)
        mock_client.__exit__ = MagicMock(return_value=False)

        with patch("httpx.Client", return_value=mock_client):
            dispatch_webhook("https://example.com/webhook", {"job_id": "1"})

        assert mock_client.post.call_count == 3


class TestDispatchWebhookPayload:
    """Tests that the correct payload is sent."""

    def test_payload_sent_as_json(self) -> None:
        """The payload should be passed as JSON to the POST request."""
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.raise_for_status = MagicMock()

        mock_client = MagicMock()
        mock_client.post.return_value = mock_response
        mock_client.__enter__ = MagicMock(return_value=mock_client)
        mock_client.__exit__ = MagicMock(return_value=False)

        payload = {"job_id": "abc-123", "status": "success", "result": {"key": "val"}}

        with patch("httpx.Client", return_value=mock_client):
            dispatch_webhook("https://example.com/webhook", payload)

        mock_client.post.assert_called_once_with(
            "https://example.com/webhook", json=payload
        )
