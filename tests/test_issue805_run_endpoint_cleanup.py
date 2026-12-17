"""#805: small correctness fixes on POST /v1/council/run.

- The caller's key is cleared on every exit path, including a failure before
  the council starts.
- A 401 carries the `WWW-Authenticate: Bearer` challenge (RFC 6750).
- An unknown `verdict_type` still falls back to synthesis (rejecting it waits
  for 2.0.0), but the caller is now told.
"""

import logging
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

KEY = "sk-or-v1-CALLER"
RESULT = ([], [], {"model": "m", "response": "r"}, {})


@pytest.fixture
def client():
    from llm_council.http_server import app

    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture
def keys():
    """Record every set and clear of the request-scoped key, in order.

    The key lives in a ContextVar inside the request's own context, so a test
    cannot look at it afterwards; the calls are what can be observed.
    """
    calls = []
    with (
        patch(
            "llm_council.http_server.set_request_api_key",
            side_effect=lambda *a: calls.append("set"),
        ),
        patch(
            "llm_council.http_server.clear_request_api_keys",
            side_effect=lambda: calls.append("clear"),
        ),
    ):
        yield calls


def _balanced(calls):
    """Every set is followed by a clear."""
    return calls.count("set") == 0 or (calls and calls[-1] == "clear")


class TestTheCallersKeyIsAlwaysCleared:
    def test_when_the_webhook_destination_is_refused(self, client, keys):
        response = client.post(
            "/v1/council/run",
            json={"prompt": "q", "api_key": KEY, "webhook_url": "http://127.0.0.1:9/hook"},
        )
        assert response.status_code == 403 and "webhook" in response.json()["detail"].lower()
        assert _balanced(keys), keys

    def test_when_building_the_webhook_config_raises(self, client, keys):
        with (
            patch("llm_council.http_server._authorize_request_webhook"),
            patch("llm_council.http_server.WebhookConfig", side_effect=RuntimeError("boom")),
        ):
            client.post(
                "/v1/council/run",
                json={"prompt": "q", "api_key": KEY, "webhook_url": "https://example.com/h"},
            )
        assert _balanced(keys), keys

    def test_when_preparing_evidence_raises(self, client, keys):
        with patch(
            "llm_council.http_server.prepare_consult_evidence", side_effect=RuntimeError("boom")
        ):
            client.post(
                "/v1/council/run",
                json={
                    "prompt": "q",
                    "api_key": KEY,
                    "evidence": [{"source": "tool@1", "content": "x"}],
                },
            )
        assert _balanced(keys), keys

    def test_on_success_the_key_is_set_then_cleared(self, client, keys):
        with patch("llm_council.http_server.run_full_council", new=AsyncMock(return_value=RESULT)):
            assert (
                client.post("/v1/council/run", json={"prompt": "q", "api_key": KEY}).status_code
                == 200
            )
        assert keys == ["set", "clear"]


class TestTheBearerChallenge:
    @pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer wrong"}])
    def test_a_401_says_how_to_authenticate(self, client, monkeypatch, headers):
        monkeypatch.setenv("LLM_COUNCIL_API_TOKEN", "right")
        response = client.post("/v1/council/run", json={"prompt": "q"}, headers=headers)
        assert response.status_code == 401
        assert response.headers["WWW-Authenticate"] == "Bearer"


class TestAnUnknownVerdictType:
    def _run(self, client, verdict_type):
        mock = AsyncMock(return_value=RESULT)
        with (
            patch("llm_council.http_server.run_full_council", new=mock),
            patch("llm_council.http_server.get_api_key", return_value="k"),
        ):
            response = client.post(
                "/v1/council/run", json={"prompt": "q", "verdict_type": verdict_type}
            )
        return response, mock

    def test_it_still_runs_as_synthesis(self, client):
        """Rejecting it is a breaking change and waits for 2.0.0."""
        from llm_council.verdict import VerdictType

        response, mock = self._run(client, "bnary")
        assert response.status_code == 200
        assert mock.call_args.kwargs["verdict_type"] is VerdictType.SYNTHESIS

    def test_the_caller_is_told(self, client, caplog):
        with caplog.at_level(logging.WARNING, logger="llm_council.http_server"):
            response, _ = self._run(client, "bnary")
        fallback = response.json()["metadata"]["verdict_type_fallback"]
        assert fallback == {"used": "synthesis", "accepted": ["synthesis", "binary", "tie_breaker"]}
        assert any("verdict_type" in r.getMessage() for r in caplog.records)
        # the caller's value is not echoed into the log
        assert not any("bnary" in r.getMessage() for r in caplog.records)

    @pytest.mark.parametrize("value", ["binary", "Binary", "TIE_BREAKER", "synthesis", None])
    def test_a_known_value_in_any_case_says_nothing(self, client, value):
        response, _ = self._run(client, value)
        assert response.status_code == 200
        assert "verdict_type_fallback" not in response.json()["metadata"]
