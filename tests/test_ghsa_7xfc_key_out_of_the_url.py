"""GHSA-7xfc-m2wc-35q7: a caller's key must not have to travel in the URL.

`GET /v1/council/stream` took the caller's OpenRouter key only as a query
parameter, and uvicorn's access log wrote the whole URL. Now:

- the key is masked before any access-log line is written;
- the key can be sent in the `X-OpenRouter-API-Key` header, or in the body of
  `POST /v1/council/stream`;
- the query parameter still works, marked deprecated in the response.
"""

import io
import logging

import pytest

from llm_council import access_log

fastapi = pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

KEY = "sk-or-v1-SUPERSECRETVALUE-DO-NOT-LOG"


class TestRedact:
    @pytest.mark.parametrize(
        "text",
        [
            f"/v1/council/stream?prompt=hello&api_key={KEY}",
            f"/v1/council/stream?api_key={KEY}&prompt=hello",
            f"/v1/council/stream?prompt=hi&API_KEY={KEY}",
            f'GET /v1/council/stream?api_key={KEY} HTTP/1.1" 200',
            f"/v1/council/stream?prompt=a&api_key={KEY}&api_key={KEY}",
        ],
    )
    def test_the_value_is_masked_and_the_rest_kept(self, text):
        masked = access_log.redact(text)
        assert KEY not in masked
        assert "api_key=[REDACTED]" in masked.lower().replace("[redacted]", "[REDACTED]")
        assert "/v1/council/stream" in masked

    @pytest.mark.parametrize(
        "name", ["api%5Fkey", "api%5fkey", "%61pi_key", "a%70i%5Fk%65y", "API%5FKEY"]
    )
    def test_a_percent_encoded_parameter_name_is_masked_too(self, name):
        """The server decodes the name before reading it, so `api%5Fkey` carries
        a key just as `api_key` does. The log line holds the raw, encoded URL."""
        masked = access_log.redact(f'GET /v1/council/stream?prompt=hi&{name}={KEY} HTTP/1.1" 200')
        assert KEY not in masked
        assert f"{name}=[REDACTED]" in masked
        assert masked.endswith(' HTTP/1.1" 200')

    def test_a_percent_encoded_key_value_is_masked(self):
        masked = access_log.redact("/v1/council/stream?api_key=sk%2Dor%2Dv1%2DSECRET&prompt=hi")
        assert "SECRET" not in masked and "prompt=hi" in masked

    def test_other_parameters_are_untouched(self):
        text = "/v1/council/stream?prompt=what+is+an+api_key&models=a,b"
        assert access_log.redact(text) == text

    def test_a_non_string_is_returned_as_is(self):
        assert access_log.redact(200) == 200


class TestTheAccessLog:
    def _logged(self, config_first):
        """One real uvicorn access-log line, formatted by uvicorn's own config."""
        import uvicorn

        from llm_council import http_server

        if config_first:
            uvicorn.Config(http_server.app)  # applies uvicorn's logging config
            access_log.install()
        else:
            access_log.install()
            uvicorn.Config(http_server.app)
        logger = logging.getLogger("uvicorn.access")
        stream = io.StringIO()
        handler = logging.StreamHandler(stream)
        handler.setFormatter(logger.handlers[0].formatter)
        logger.addHandler(handler)
        try:
            logger.info(
                '%s - "%s %s HTTP/%s" %d',
                "127.0.0.1:61399",
                "GET",
                f"/v1/council/stream?prompt=hello&api_key={KEY}",
                "1.1",
                200,
            )
        finally:
            logger.removeHandler(handler)
        return stream.getvalue()

    @pytest.mark.parametrize("config_first", [True, False])
    def test_the_key_never_reaches_a_log_line(self, config_first):
        line = self._logged(config_first)
        assert "/v1/council/stream?prompt=hello" in line
        assert KEY not in line
        assert "[REDACTED]" in line

    def test_installing_twice_adds_one_filter(self):
        access_log.install()
        access_log.install()
        filters = logging.getLogger("uvicorn.access").filters
        assert len([f for f in filters if isinstance(f, access_log.RedactKeys)]) == 1

    def test_importing_the_app_installs_it(self):
        from llm_council import http_server  # noqa: F401

        filters = logging.getLogger("uvicorn.access").filters
        assert any(isinstance(f, access_log.RedactKeys) for f in filters)


@pytest.fixture
def client(monkeypatch):
    from llm_council import http_server

    seen = {}

    async def events(prompt, models, api_key, **kwargs):
        seen.update(prompt=prompt, models=models, api_key=api_key, **kwargs)
        yield "event: council.complete\ndata: {}\n\n"

    monkeypatch.setattr(http_server, "council_event_generator", events)
    monkeypatch.setattr(http_server, "get_api_key", lambda provider: None)
    monkeypatch.delenv("LLM_COUNCIL_API_TOKEN", raising=False)
    test_client = TestClient(
        http_server.app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000)
    )
    test_client.seen = seen
    return test_client


def test_the_server_really_does_accept_an_encoded_name(client):
    """Why the encoded form matters: this request reaches the council with the key."""
    client.get(f"/v1/council/stream?prompt=hello&api%5Fkey={KEY}")
    assert client.seen["api_key"] == KEY


class TestSendingTheKeyOutsideTheUrl:
    def test_a_header_carries_the_key_on_get(self, client):
        response = client.get(
            "/v1/council/stream?prompt=hello", headers={"X-OpenRouter-API-Key": KEY}
        )
        assert response.status_code == 200
        assert client.seen["api_key"] == KEY
        assert "deprecation" not in {h.lower() for h in response.headers}

    def test_a_post_body_carries_the_key(self, client):
        response = client.post(
            "/v1/council/stream",
            json={"prompt": "hello", "api_key": KEY, "models": "a/b,c/d", "stream_tokens": True},
        )
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        assert "council.complete" in response.text
        assert client.seen == {
            "prompt": "hello",
            "models": "a/b,c/d",
            "api_key": KEY,
            "stream_tokens": True,
        }

    def test_a_post_header_also_works(self, client):
        response = client.post(
            "/v1/council/stream", json={"prompt": "hello"}, headers={"X-OpenRouter-API-Key": KEY}
        )
        assert response.status_code == 200
        assert client.seen["api_key"] == KEY

    def test_the_header_wins_over_the_query_parameter(self, client):
        client.get(
            "/v1/council/stream?prompt=hello&api_key=from-url",
            headers={"X-OpenRouter-API-Key": KEY},
        )
        assert client.seen["api_key"] == KEY

    def test_no_key_anywhere_is_still_a_400(self, client):
        assert client.get("/v1/council/stream?prompt=hello").status_code == 400
        assert client.post("/v1/council/stream", json={"prompt": "hello"}).status_code == 400

    def test_post_requires_a_prompt(self, client):
        assert client.post("/v1/council/stream", json={"api_key": KEY}).status_code == 422


class TestTheQueryParameterIsDeprecatedNotRemoved:
    def test_it_still_works(self, client):
        response = client.get(f"/v1/council/stream?prompt=hello&api_key={KEY}")
        assert response.status_code == 200
        assert client.seen["api_key"] == KEY

    def test_the_response_says_it_is_deprecated_without_echoing_the_key(self, client):
        response = client.get(f"/v1/council/stream?prompt=hello&api_key={KEY}")
        assert response.headers["Deprecation"] == "true"
        assert "X-OpenRouter-API-Key" in response.headers["X-LLM-Council-Deprecated"]
        assert KEY not in str(response.headers)

    def test_a_key_in_the_url_is_flagged_even_when_a_header_is_also_sent(self, client):
        """The header wins, but the URL still carried a key into the logs."""
        response = client.get(
            "/v1/council/stream?prompt=hello&api_key=from-url",
            headers={"X-OpenRouter-API-Key": KEY},
        )
        assert response.headers["Deprecation"] == "true"

    def test_a_header_alone_is_not_flagged(self, client):
        response = client.get(
            "/v1/council/stream?prompt=hello", headers={"X-OpenRouter-API-Key": KEY}
        )
        assert "Deprecation" not in response.headers

    def test_a_warning_is_logged_without_the_key(self, client, caplog):
        with caplog.at_level(logging.WARNING, logger="llm_council.http_server"):
            client.get(f"/v1/council/stream?prompt=hello&api_key={KEY}")
        assert "api_key" in caplog.text and "deprecated" in caplog.text.lower()
        assert KEY not in caplog.text
