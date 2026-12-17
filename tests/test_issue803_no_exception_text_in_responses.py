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


class TestARunThatRaisesInsideAStage:
    """The 1.0.0 tests replaced the whole orchestrator, so they could not see
    text the orchestrator itself puts into its result. These raise inside a
    stage and scan everything the caller receives."""

    def _stream(self, target, caplog):
        from llm_council.http_server import app

        async def boom(*args, **kwargs):
            raise RuntimeError(SECRET)

        with (
            patch(target, new=boom),
            patch("llm_council.http_server.get_api_key", return_value="test-key"),
            caplog.at_level(logging.ERROR, logger="llm_council.webhooks._council_runner"),
        ):
            return TestClient(app).get("/v1/council/stream?prompt=q")

    def test_nothing_on_the_stream_carries_the_exception_text(self, caplog):
        response = self._stream("llm_council.council_stages.query_models_with_progress", caplog)
        assert "event: council.error" in response.text
        assert "LEAK" not in response.text and "internal.example" not in response.text

    def test_the_error_names_a_reference_that_is_in_the_log_with_the_detail(self, caplog):
        import json

        response = self._stream("llm_council.council_stages.query_models_with_progress", caplog)
        lines = response.text.splitlines()
        data = json.loads(lines[lines.index("event: council.error") + 1].removeprefix("data: "))
        assert data["status"] == "failed"
        assert data["error"].startswith("Council deliberation failed.")
        assert data["request_id"] in data["error"]
        logged = [r.getMessage() for r in caplog.records if data["request_id"] in r.getMessage()]
        assert logged and "LEAK" in logged[0], "the detail must be findable in the server log"
        assert "\n" not in logged[0]

    def test_a_run_where_every_model_failed_keeps_its_own_message(self):
        """That message is written by the council, not taken from an exception,
        and tells the caller something useful."""
        from llm_council.http_server import app

        async def nobody(*args, **kwargs):
            return {}

        with (
            patch("llm_council.council_stages.query_models_with_progress", new=nobody),
            patch("llm_council.http_server.get_api_key", return_value="test-key"),
        ):
            response = TestClient(app).get("/v1/council/stream?prompt=q")
        assert "All models failed to respond" in response.text


class TestTheCallersWebhook:
    @pytest.mark.asyncio
    async def test_the_error_payload_does_not_carry_the_exception_text(self):
        from llm_council.webhooks import run_session

        sent = []

        class Bridge:
            async def emit_webhook(self, event, data, duration):
                sent.append(data)

        session = run_session._Session()
        session._bridge = Bridge()
        await session.fail(RuntimeError(SECRET))

        (data,) = sent
        assert "LEAK" not in str(data) and "internal.example" not in str(data)
        assert data["status"] == "failed"
        assert data["error_type"] == "RuntimeError"
        assert data["error"].startswith("Council deliberation failed")
