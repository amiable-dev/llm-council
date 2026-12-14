"""Characterisation of the MCP `council_health_check` tool, before it is broken up (#720).

The tool reads configuration, resolves the tier a real run would use, pings a
cheap model, optionally probes the chairman, and reports `ready`. These tests
pin all of that as it behaves TODAY, so the split can be checked against it.
They assert no opinion on whether the behaviour is right.

Everything the tool reads from outside itself is scripted: the configured models
and chairman, the API key and its source, the tier's models and budgets, the
package version, the external-telemetry status, the clock, and the two model
calls. Each transcript records the model calls made and the parsed JSON answer.

To re-record after an INTENDED change:

    UPDATE_CHARACTERISATION=1 pytest tests/test_characterise_council_health_check.py

then review the diff of the fixture files like any other code change.
"""

import importlib.metadata
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

FIXTURES = Path(__file__).parent / "fixtures" / "council_health_check"

PROBE = "probe/lite"
CHAIR = "cfg/chair"
MODELS = ["cfg/one", "cfg/two", "cfg/three"]

OK = {"status": "ok", "content": "pong"}
BOOM = RuntimeError("boom")

#: name -> overrides of `_run`'s keyword arguments
SCENARIOS = {
    # --- ready ---
    "ready_with_chairman_probe": {},
    "ready_without_chairman_probe": {"args": {"deep": False}},
    "tier_quick": {"args": {"tier": "quick"}},
    "unknown_tier_falls_back_to_high": {"args": {"tier": "extreme"}},
    "version_unknown": {"version": BOOM},
    "telemetry_enabled": {"telemetry": {"enabled": True, "endpoint": "http://collector"}},
    "telemetry_status_raises": {"telemetry": BOOM},
    "tier_budget_unreadable": {"tier_timeout": BOOM},
    # --- configuration ---
    "config_models_unreadable": {"configured": BOOM},
    "config_chairman_unreadable": {"chairman": BOOM},
    "config_key_unreadable": {"api_key": BOOM},
    "config_key_source_unreadable": {"key_source": BOOM},
    "no_api_key": {"api_key": ""},
    "no_api_key_and_tier_unresolvable": {"api_key": "", "tier_models": BOOM},
    "models_disagree_with_tier": {"tier_models": ["tier/a", "tier/b"]},
    "models_agree_in_another_order": {"tier_models": list(reversed(MODELS))},
    "tier_unresolvable": {"tier_models": BOOM},
    "tier_unresolvable_without_chairman_probe": {"tier_models": BOOM, "args": {"deep": False}},
    "tier_resolves_to_no_models": {"tier_models": []},
    "tier_resolves_to_no_models_and_none_configured": {"tier_models": [], "configured": []},
    # --- the connectivity probe ---
    "probe_fails_with_detail": {"probe": {"status": "error", "error": "401 unauthorized"}},
    "probe_fails_without_detail": {"probe": {"status": "timeout"}},
    "probe_raises": {"probe": BOOM},
    "probe_fails_and_tier_unresolvable": {
        "probe": {"status": "rate_limited", "error": "429"},
        "tier_models": BOOM,
    },
    # --- the chairman probe ---
    "chairman_fails_with_detail": {"chair": {"status": "timeout", "error": "took too long"}},
    "chairman_fails_without_detail": {"chair": {"status": "error"}},
    "chairman_raises": {"chair": BOOM},
    "chairman_fails_and_tier_unresolvable": {
        "chair": {"status": "error", "error": "down"},
        "tier_models": BOOM,
    },
    "chairman_ok_but_tier_has_no_models": {"tier_models": []},
}


def _or_raise(value):
    def read(*args, **kwargs):
        if isinstance(value, BaseException):
            raise value
        return value

    return read


async def _run(
    monkeypatch,
    *,
    args=None,
    configured=MODELS,
    chairman=CHAIR,
    api_key="sk-test",
    key_source="environment",
    tier_models=MODELS,
    tier_timeout=None,
    version="9.9.9",
    telemetry=None,
    probe=OK,
    chair=OK,
):
    from llm_council import mcp_server
    from llm_council.observability import external_spend

    calls = []
    clock = iter(range(0, 10_000))

    async def fake_query(model, messages, timeout):
        calls.append({"model": model, "messages": messages, "timeout": timeout})
        answer = probe if model == PROBE else chair
        if isinstance(answer, BaseException):
            raise answer
        return dict(answer)

    def tier_contract(tier):
        if isinstance(tier_models, BaseException):
            raise tier_models
        return SimpleNamespace(allowed_models=tier_models)

    def timeout_for(tier):
        if isinstance(tier_timeout, BaseException):
            raise tier_timeout
        return {"total": {"quick": 30, "balanced": 90, "high": 180, "reasoning": 600}[tier]}

    pools = {"quick": [], "balanced": [], "high": [], "reasoning": []}
    monkeypatch.setattr(mcp_server, "_get_council_models", _or_raise(configured))
    monkeypatch.setattr(mcp_server, "_get_chairman_model", _or_raise(chairman))
    monkeypatch.setattr(mcp_server, "_get_openrouter_api_key", _or_raise(api_key))
    monkeypatch.setattr(mcp_server, "get_key_source", _or_raise(key_source))
    monkeypatch.setattr(mcp_server, "_get_tier_model_pools", lambda: pools)
    monkeypatch.setattr(mcp_server, "_get_tier_timeout", timeout_for)
    monkeypatch.setattr(mcp_server, "create_tier_contract", tier_contract)
    monkeypatch.setattr(mcp_server, "query_model_with_status", fake_query)
    monkeypatch.setattr(mcp_server, "DEFAULT_HEALTH_CHECK_MODEL", PROBE)
    # Each reading of the clock is 50 ms after the last, so latencies are fixed.
    monkeypatch.setattr(mcp_server, "time", SimpleNamespace(time=lambda: next(clock) * 0.05))
    monkeypatch.setattr(importlib.metadata, "version", _or_raise(version))
    monkeypatch.setattr(
        external_spend,
        "telemetry_status",
        _or_raise(telemetry if telemetry is not None else {"enabled": False, "reason": "off"}),
    )

    output = await mcp_server.council_health_check(**(args or {}))
    return {"model_calls": calls, "answer": json.loads(output)}


def _dump(transcript):
    return json.dumps(transcript, indent=1, sort_keys=True, ensure_ascii=False) + "\n"


def _differences(actual, recorded, path=""):
    """One line per differing leaf, so a failure names what changed."""
    if isinstance(actual, dict) and isinstance(recorded, dict):
        out = []
        for key in sorted(set(actual) | set(recorded)):
            if key not in actual:
                out.append(f"{path}/{key}: missing now, recorded {str(recorded[key])[:100]!r}")
            elif key not in recorded:
                out.append(f"{path}/{key}: new, now {str(actual[key])[:100]!r}")
            else:
                out += _differences(actual[key], recorded[key], f"{path}/{key}")
        return out
    if actual != recorded:
        return [f"{path}: now {str(actual)[:110]!r}, recorded {str(recorded)[:110]!r}"]
    return []


@pytest.mark.parametrize("name", sorted(SCENARIOS))
async def test_scenario_matches_its_recorded_transcript(name, monkeypatch):
    transcript = json.loads(_dump(await _run(monkeypatch, **SCENARIOS[name])))
    path = FIXTURES / f"{name}.json"
    if os.environ.get("UPDATE_CHARACTERISATION"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(_dump(transcript), encoding="utf-8")
    assert path.exists(), f"no recorded transcript for {name}; see the module docstring"
    recorded = json.loads(path.read_text(encoding="utf-8"))
    assert transcript == recorded, "\n".join(_differences(transcript, recorded)[:40])


def test_every_recorded_transcript_has_a_scenario():
    """A fixture nobody reads is a behaviour nobody checks."""
    assert {p.stem for p in FIXTURES.glob("*.json")} == set(SCENARIOS)


async def test_the_answer_keeps_its_key_order(monkeypatch):
    """Callers read this JSON as text too, and the recordings sort their keys,
    so the order is pinned here: `ready_scope` sits near the top, beside what it
    qualifies."""
    answer = (await _run(monkeypatch))["answer"]
    assert list(answer) == [
        "version",
        "ready_scope",
        "api_key_configured",
        "key_source",
        "default_tier",
        "council_size",
        "chairman_model",
        "models",
        "estimated_duration",
        "external_telemetry",
        "api_connectivity",
        "ready",
        "message",
        "chairman_connectivity",
    ]
