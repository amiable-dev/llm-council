"""#804: optional limits on what one HTTP request may ask for.

All three are OFF unless the operator sets them: a default that refused a
request 1.0.0 served would be a breaking change. The decision is a pure
function in `http_limits`; the server only applies it.
"""

import asyncio
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from llm_council import http_limits as limits

RESULT = ([], [], {"model": "m", "response": "r"}, {})
NONE = limits.Limits(None, None, None)


class TestFromEnv:
    def test_nothing_set_means_no_limits(self):
        assert limits.from_env({}) == NONE

    def test_values_are_read(self):
        env = {limits.PROMPT_ENV: "2000", limits.MODELS_ENV: " 5 ", limits.CONCURRENT_ENV: "3"}
        assert limits.from_env(env) == limits.Limits(2000, 5, 3)

    @pytest.mark.parametrize("off", ["", "  ", "0"])
    def test_empty_or_zero_means_no_limit(self, off):
        assert limits.from_env({limits.PROMPT_ENV: off}).max_prompt_chars is None

    @pytest.mark.parametrize("bad", ["ten", "-1", "1.5", "1e3", "10k", "0x10"])
    @pytest.mark.parametrize("name", [limits.PROMPT_ENV, limits.MODELS_ENV, limits.CONCURRENT_ENV])
    def test_a_value_that_is_not_a_whole_number_is_an_error_naming_the_variable(self, name, bad):
        """A typo must not silently mean "no limit"."""
        with pytest.raises(limits.Misconfigured, match=name) as error:
            limits.from_env({name: bad})
        assert bad not in str(error.value) or bad in name

    def test_an_absurdly_long_number_is_the_same_error_not_a_crash(self):
        """Python refuses to convert a number of more than 4300 digits."""
        with pytest.raises(limits.Misconfigured, match=limits.PROMPT_ENV):
            limits.from_env({limits.PROMPT_ENV: "9" * 5000})

    def test_a_large_but_sensible_number_is_accepted(self):
        assert limits.from_env({limits.PROMPT_ENV: "2000000000"}).max_prompt_chars == 2_000_000_000


class TestCountModels:
    @pytest.mark.parametrize(
        "models, expected",
        [(None, 0), ("", 0), ([], 0), ("a/b", 1), ("a/b, c/d ,", 2), (["a/b", "c/d", "e/f"], 3)],
    )
    def test_it_counts_a_list_or_a_comma_separated_string(self, models, expected):
        assert limits.count_models(models) == expected


class TestRefusal:
    def test_no_limits_refuses_nothing(self):
        assert limits.refusal(prompt="x" * 10**6, model_count=500, limits=NONE) is None

    def test_a_prompt_at_the_limit_passes_and_one_over_is_413(self):
        cap = limits.Limits(10, None, None)
        assert limits.refusal(prompt="x" * 10, model_count=0, limits=cap) is None
        refused = limits.refusal(prompt="x" * 11, model_count=0, limits=cap)
        assert refused.status == 413
        assert "10" in refused.reason and limits.PROMPT_ENV in refused.reason

    def test_models_at_the_limit_pass_and_one_over_is_422(self):
        cap = limits.Limits(None, 2, None)
        assert limits.refusal(prompt="q", model_count=2, limits=cap) is None
        refused = limits.refusal(prompt="q", model_count=3, limits=cap)
        assert refused.status == 422 and limits.MODELS_ENV in refused.reason

    def test_the_reason_never_echoes_the_prompt(self):
        refused = limits.refusal(
            prompt="SECRET" * 5, model_count=0, limits=limits.Limits(3, None, None)
        )
        assert "SECRET" not in refused.reason


class TestSlots:
    def test_no_limit_always_grants(self):
        slots = limits.Slots()
        assert all(slots.take(None) for _ in range(100))

    def test_it_grants_up_to_the_limit_then_refuses_until_one_is_given_back(self):
        slots = limits.Slots()
        assert slots.take(2) and slots.take(2)
        assert not slots.take(2)
        slots.give()
        assert slots.take(2)

    def test_giving_back_more_than_was_taken_does_not_go_negative(self):
        slots = limits.Slots()
        slots.give()
        assert slots.in_use == 0


@pytest.fixture
def client(monkeypatch):
    from llm_council import http_server

    for name in (limits.PROMPT_ENV, limits.MODELS_ENV, limits.CONCURRENT_ENV):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(http_server, "_slots", limits.Slots())
    monkeypatch.setattr(http_server, "get_api_key", lambda provider: "server-key")
    monkeypatch.setattr(http_server, "run_full_council", AsyncMock(return_value=RESULT))

    async def events(*args, **kwargs):
        yield "event: council.complete\ndata: {}\n\n"

    monkeypatch.setattr(http_server, "council_event_generator", events)
    return TestClient(http_server.app)


def _all_three(client, prompt="q", models=None):
    """The same request on every surface that starts a council."""
    stream_models = ",".join(models) if models else None
    body = {"prompt": prompt, **({"models": models} if models else {})}
    stream_body = {"prompt": prompt, **({"models": stream_models} if models else {})}
    params = {"prompt": prompt, **({"models": stream_models} if models else {})}
    return [
        client.post("/v1/council/run", json=body),
        client.post("/v1/council/stream", json=stream_body),
        client.get("/v1/council/stream", params=params),
    ]


class TestTheServerAppliesThem:
    def test_with_nothing_set_a_huge_request_is_served_as_before(self, client):
        for response in _all_three(client, "x" * 40_000, [f"m/{i}" for i in range(40)]):
            assert response.status_code == 200

    def test_a_prompt_over_the_limit_is_413_on_every_surface(self, client, monkeypatch):
        monkeypatch.setenv(limits.PROMPT_ENV, "100")
        assert [r.status_code for r in _all_three(client, "x" * 101)] == [413, 413, 413]
        assert [r.status_code for r in _all_three(client, "x" * 100)] == [200, 200, 200]

    def test_too_many_models_is_422_on_every_surface(self, client, monkeypatch):
        monkeypatch.setenv(limits.MODELS_ENV, "2")
        assert [r.status_code for r in _all_three(client, models=["a/1", "a/2", "a/3"])] == [
            422
        ] * 3
        assert [r.status_code for r in _all_three(client, models=["a/1", "a/2"])] == [200] * 3

    def test_a_refused_request_never_starts_a_council(self, client, monkeypatch):
        from llm_council import http_server

        monkeypatch.setenv(limits.PROMPT_ENV, "5")
        _all_three(client, "x" * 6)
        http_server.run_full_council.assert_not_called()

    def test_a_bad_setting_is_a_503_that_names_the_variable(self, client, monkeypatch):
        monkeypatch.setenv(limits.MODELS_ENV, "lots")
        for response in _all_three(client):
            assert response.status_code == 503
            assert limits.MODELS_ENV in response.json()["detail"]

    def test_size_is_checked_before_anything_else_on_every_surface(self, client, monkeypatch):
        """With no key available the three surfaces used to disagree: one said
        413 and two said 400."""
        from llm_council import http_server

        monkeypatch.setattr(http_server, "get_api_key", lambda provider: None)
        monkeypatch.setenv(limits.PROMPT_ENV, "5")
        assert [r.status_code for r in _all_three(client, "x" * 6)] == [413, 413, 413]
        monkeypatch.setenv(limits.PROMPT_ENV, "lots")
        assert [r.status_code for r in _all_three(client)] == [503, 503, 503]
        assert http_server._slots.in_use == 0

    def test_health_is_not_limited(self, client, monkeypatch):
        monkeypatch.setenv(limits.MODELS_ENV, "lots")
        assert client.get("/health").status_code == 200


class TestConcurrency:
    def test_a_full_server_answers_429_with_retry_after(self, client, monkeypatch):
        from llm_council import http_server

        monkeypatch.setenv(limits.CONCURRENT_ENV, "1")
        assert http_server._slots.take(1)  # someone else's run
        for response in _all_three(client):
            assert response.status_code == 429
            assert response.headers["Retry-After"].isdigit()
        http_server.run_full_council.assert_not_called()

    def test_every_way_a_request_ends_gives_the_slot_back(self, client, monkeypatch):
        from llm_council import http_server

        monkeypatch.setenv(limits.CONCURRENT_ENV, "1")
        for _ in range(3):  # would be 429 on the second pass if a slot leaked
            assert [r.status_code for r in _all_three(client)] == [200, 200, 200]
        assert http_server._slots.in_use == 0

        monkeypatch.setattr(
            http_server, "run_full_council", AsyncMock(side_effect=RuntimeError("boom"))
        )
        failing = TestClient(http_server.app, raise_server_exceptions=False)
        assert failing.post("/v1/council/run", json={"prompt": "q"}).status_code == 500
        assert http_server._slots.in_use == 0

        # a refusal for another reason does not hold a slot either
        monkeypatch.setattr(http_server, "get_api_key", lambda provider: None)
        assert client.get("/v1/council/stream", params={"prompt": "q"}).status_code == 400
        assert client.post("/v1/council/run", json={"prompt": "q"}).status_code == 400
        assert http_server._slots.in_use == 0

    def test_a_stream_that_fails_midway_gives_the_slot_back(self, client, monkeypatch):
        from llm_council import http_server

        async def breaks(*args, **kwargs):
            yield "event: council.deliberation_start\ndata: {}\n\n"
            raise RuntimeError("boom")

        monkeypatch.setenv(limits.CONCURRENT_ENV, "1")
        monkeypatch.setattr(http_server, "council_event_generator", breaks)
        failing = TestClient(http_server.app, raise_server_exceptions=False)
        try:
            failing.get("/v1/council/stream", params={"prompt": "q"})
        except Exception:
            pass
        assert http_server._slots.in_use == 0

    def test_a_stream_that_cannot_even_be_built_gives_the_slot_back(self, client, monkeypatch):
        from llm_council import http_server

        def refuses(*args, **kwargs):
            raise RuntimeError("boom")

        monkeypatch.setenv(limits.CONCURRENT_ENV, "1")
        monkeypatch.setattr(http_server, "council_event_generator", refuses)
        failing = TestClient(http_server.app, raise_server_exceptions=False)
        assert failing.get("/v1/council/stream", params={"prompt": "q"}).status_code == 500
        assert http_server._slots.in_use == 0

    def test_a_slot_is_held_while_a_run_is_in_progress(self, client, monkeypatch):
        from llm_council import http_server

        seen = []

        async def slow(*args, **kwargs):
            seen.append(http_server._slots.in_use)
            await asyncio.sleep(0)
            return RESULT

        monkeypatch.setenv(limits.CONCURRENT_ENV, "4")
        monkeypatch.setattr(http_server, "run_full_council", slow)
        assert client.post("/v1/council/run", json={"prompt": "q"}).status_code == 200
        assert seen == [1] and http_server._slots.in_use == 0
