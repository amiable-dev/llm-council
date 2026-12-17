"""#803: an exception's text stays in the server log, never in a response.

A provider or configuration error can carry URLs and request details. The
caller gets a fixed message and a reference; the operator finds the detail in
the log under that reference.
"""

import logging
import re
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

SECRET = "https://internal.example/v1?token=sk-or-v1-LEAK"


class TestTheRunEndpoint:
    def _fail(self, caplog):
        from llm_council.http_server import app

        with (
            patch("llm_council.http_server.run_full_council", side_effect=RuntimeError(SECRET)),
            patch("llm_council.http_server.get_api_key", return_value="test-key"),
            caplog.at_level(logging.ERROR, logger="llm_council.http_server"),
        ):
            return TestClient(app).post("/v1/council/run", json={"prompt": "q"})

    def test_the_response_does_not_carry_the_exception_text(self, caplog):
        response = self._fail(caplog)
        assert response.status_code == 500
        assert "LEAK" not in response.text
        assert "internal.example" not in response.text
        assert "RuntimeError" not in response.text

    def test_the_response_gives_a_reference_the_log_also_carries(self, caplog):
        response = self._fail(caplog)
        detail = response.json()["detail"]
        assert detail.startswith("Council deliberation failed.")
        reference = re.search(r"Reference: ([0-9a-f]{12})\b", detail).group(1)
        logged = [r for r in caplog.records if reference in r.getMessage()]
        assert logged, "the reference is not in the server log"
        assert logged[0].exc_info is not None, "the log record carries no traceback"

    def test_a_deliberate_http_error_keeps_its_own_message(self):
        """Only unexpected exceptions are made generic."""
        from fastapi import HTTPException
        from llm_council.http_server import app

        with (
            patch(
                "llm_council.http_server.run_full_council",
                side_effect=HTTPException(status_code=418, detail="teapot"),
            ),
            patch("llm_council.http_server.get_api_key", return_value="test-key"),
        ):
            response = TestClient(app).post("/v1/council/run", json={"prompt": "q"})
        assert response.status_code == 418 and response.json()["detail"] == "teapot"


class TestTheStream:
    @pytest.mark.asyncio
    async def test_the_error_event_does_not_carry_the_exception_text(self, caplog):
        from llm_council.webhooks._council_runner import run_council

        with (
            patch(
                "llm_council.webhooks._council_runner.run_council_with_fallback",
                side_effect=RuntimeError(SECRET),
            ),
            caplog.at_level(logging.ERROR, logger="llm_council.webhooks._council_runner"),
        ):
            events = [event async for event in run_council("q")]

        (error,) = [e for e in events if e["event"] == "council.error"]
        data = error["data"]
        assert "LEAK" not in str(data) and "internal.example" not in str(data)
        assert data["error"].startswith("Council deliberation failed.")
        # the stream's own request id is the reference
        assert data["request_id"] in data["error"]
        logged = [r for r in caplog.records if data["request_id"] in r.getMessage()]
        assert logged and logged[0].exc_info is not None
