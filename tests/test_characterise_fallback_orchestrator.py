"""Characterisation tests for `run_council_with_fallback` (#720).

The function is 625 lines with a cyclomatic complexity of 47 and is about to be
broken up. These tests record what it does today, for every path through it, so
that a change in behaviour during that work turns a test red.

Each scenario compares a full transcript (result, progress calls, stream
events, layer events, model calls per stage with their timeouts, telemetry,
files written) with a recorded one in `tests/fixtures/fallback_orchestrator/`.
A recorded transcript is a statement of what the code does, not of what it
should do: where a scenario pins a suspected defect, its entry says so.

To re-record after an intended behaviour change:

    UPDATE_CHARACTERISATION=1 pytest tests/test_characterise_fallback_orchestrator.py

then review the diff of the fixture files like any other code change.
"""

import dataclasses
import json
import os
from pathlib import Path

import pytest
from fallback_harness import (  # noqa: F401  (pinned_config is a fixture)
    CONFIGURED_CHAIRMAN,
    CONFIGURED_MODELS,
    MODELS,
    FakeGateway,
    failed,
    pinned_config,
    run_scenario,
)

from llm_council.tier_contract import create_tier_contract
from llm_council.verdict import VerdictType

FIXTURES = Path(__file__).parent / "fixtures" / "fallback_orchestrator"

#: The overall deadline in the deadline scenarios. Every fake answer that should
#: arrive first does so within 0.05s, so a slow machine still has a wide margin.
DEADLINE = 0.6

BINARY_VERDICT = {
    "status": "ok",
    "latency_ms": 7,
    "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15, "cost": 0.002},
    "content": '{"verdict": "approved", "confidence": 0.9, "rationale": "It holds."}',
}


def _tier(name: str):
    """A tier contract with its model pool pinned (the packaged pools change)."""
    return dataclasses.replace(create_tier_contract(name), allowed_models=["tier/one", "tier/two"])


def _gw(by_key=None, reviews="agree"):
    """A fake gateway scripted by "stage" or "stage:model"; the rest answer normally."""
    by_key = by_key or {}

    def script(stage, model):
        return by_key.get(f"{stage}:{model}", by_key.get(stage))

    return FakeGateway(script=script, reviews=reviews)


# name -> (harness kwargs builder). Builders run inside the test so every
# scenario gets a fresh gateway.
SCENARIOS = {
    # --- the complete path ---------------------------------------------------
    "complete": lambda: {},
    "complete_no_consumers": lambda: {"with_progress": False},
    "complete_stream_consumer": lambda: {"with_events": True},
    "complete_stream_consumer_no_progress": lambda: {"with_events": True, "with_progress": False},
    "complete_reviewers_disagree": lambda: {"gateway": _gw(reviews="rotate")},
    "complete_reviewers_score": lambda: {"gateway": _gw(reviews="scored_outlier")},
    "complete_telemetry_enabled": lambda: {"with_telemetry": True},
    "complete_all_sinks": lambda: {"with_sinks": True, "with_telemetry": True},
    "complete_stream_synthesis": lambda: {"with_events": True, "stream_synthesis": True},
    "complete_stream_synthesis_no_consumer": lambda: {"stream_synthesis": True},
    "complete_request_id": lambda: {"with_events": True, "request_id": "req-123"},
    # --- where the models come from -------------------------------------------
    # SUSPECTED DEFECT (#780), pinned as it behaves today: in every scenario
    # stage 2 is reviewed by the configured council, whatever models stage 1
    # used; and the triage scenarios ignore the explicit `models` they pass.
    "models_default": lambda: {"models": None},
    "models_from_tier": lambda: {"models": None, "tier_contract": _tier("balanced")},
    "models_explicit_beat_tier": lambda: {"tier_contract": _tier("high")},
    "models_tier_timeouts": lambda: {
        "models": None,
        "tier_contract": _tier("reasoning"),
        "per_model_timeout": 150.0,
    },
    # SUSPECTED DEFECT (#781): no shadow-vote event is ever emitted.
    "models_frontier_tier": lambda: {"models": None, "tier_contract": _tier("frontier")},
    "triage_wildcard": lambda: {"use_wildcard": True},
    "triage_optimize_prompts": lambda: {"optimize_prompts": True},
    "triage_wildcard_with_tier": lambda: {
        "models": None,
        "use_wildcard": True,
        "tier_contract": _tier("balanced"),
    },
    # --- degraded stage 1 ------------------------------------------------------
    "stage1_one_model_fails": lambda: {"gateway": _gw({"stage1:test/beta": failed("error")})},
    "stage1_one_model_rate_limited": lambda: {
        "gateway": _gw({"stage1:test/beta": failed("rate_limited")})
    },
    # SUSPECTED DEFECT (#781): this exit emits no completion event.
    "stage1_all_models_fail": lambda: {"gateway": _gw({"stage1": failed("error")})},
    "stage1_gateway_raises": lambda: {"gateway": _gw({"stage1": "raise"})},
    # --- later stages fail -----------------------------------------------------
    "stage2_all_reviewers_fail": lambda: {"gateway": _gw({"stage2": failed("error")})},
    "stage2_gateway_raises": lambda: {"gateway": _gw({"stage2": "raise"})},
    "stage3_chairman_fails": lambda: {"gateway": _gw({"stage3": failed("timeout")})},
    "stage3_gateway_raises": lambda: {"gateway": _gw({"stage3": "raise"})},
    # --- the global deadline fires ---------------------------------------------
    "deadline_in_stage1_some_answered": lambda: {
        "gateway": _gw({"stage1:test/gamma": "hang"}),
        "synthesis_deadline": DEADLINE,
    },
    "deadline_in_stage1_one_answered": lambda: {
        "gateway": _gw({"stage1:test/beta": "hang", "stage1:test/gamma": "hang"}),
        "synthesis_deadline": DEADLINE,
    },
    "deadline_in_stage1_none_answered": lambda: {
        "gateway": _gw({"stage1": "hang"}),
        "synthesis_deadline": DEADLINE,
    },
    "deadline_in_stage1_one_errored_rest_hung": lambda: {
        "gateway": _gw(
            {
                "stage1:test/alpha": failed("error"),
                "stage1:test/beta": "hang",
                "stage1:test/gamma": "hang",
            }
        ),
        "synthesis_deadline": DEADLINE,
    },
    # Stage 2 has two code paths. With no progress or stream consumer the
    # reviewers run as one batch, and the deadline cancels it:
    "deadline_in_stage2_batch": lambda: {
        "gateway": _gw({"stage2": "hang"}),
        "synthesis_deadline": DEADLINE,
        "with_progress": False,
    },
    # SUSPECTED DEFECT (#779), pinned as it behaves today. With a consumer, stage 2
    # watches reviewers one by one and swallows the deadline's cancellation, so
    # the run carries on past `synthesis_deadline` and reports "complete".
    "deadline_in_stage2_incremental_is_ignored": lambda: {
        "gateway": _gw({"stage2": ("slow", 2 * DEADLINE)}),
        "synthesis_deadline": DEADLINE,
    },
    "deadline_all_sinks": lambda: {
        "gateway": _gw({"stage3": "hang"}),
        "synthesis_deadline": DEADLINE,
        "with_sinks": True,
        "with_events": True,
    },
    "deadline_in_stage3": lambda: {
        "gateway": _gw({"stage3": "hang"}),
        "synthesis_deadline": DEADLINE,
    },
    "deadline_quick_synthesis_fails": lambda: {
        "gateway": _gw({"stage2": "hang", "quick_synthesis": failed("error")}),
        "synthesis_deadline": DEADLINE,
        "with_progress": False,
    },
    "deadline_with_tier_and_no_progress": lambda: {
        "gateway": _gw({"stage2": "hang"}),
        "synthesis_deadline": DEADLINE,
        "models": None,
        "tier_contract": _tier("balanced"),
        "per_model_timeout": 45.0,
        "with_progress": False,
    },
    # --- verdict modes ---------------------------------------------------------
    "verdict_binary": lambda: {
        "gateway": _gw({"stage3": BINARY_VERDICT}),
        "verdict_type": VerdictType.BINARY,
    },
    "verdict_binary_deadlock": lambda: {
        "gateway": _gw({"stage3": BINARY_VERDICT}, reviews="tie"),
        "verdict_type": VerdictType.BINARY,
    },
    "verdict_binary_unparseable": lambda: {"verdict_type": VerdictType.BINARY},
    "verdict_tie_breaker": lambda: {
        "gateway": _gw({"stage3": BINARY_VERDICT}),
        "verdict_type": VerdictType.TIE_BREAKER,
    },
    "dissent_synthesis": lambda: {
        "gateway": _gw(reviews="scored_outlier"),
        "include_dissent": True,
    },
    "dissent_requested_none_found": lambda: {"include_dissent": True},
    "dissent_binary": lambda: {
        "gateway": _gw({"stage3": BINARY_VERDICT}, reviews="scored_outlier"),
        "include_dissent": True,
        "verdict_type": VerdictType.BINARY,
    },
    # --- consumers that fail ---------------------------------------------------
    "progress_consumer_raises": lambda: {"progress_raises": True},
    "event_consumer_raises": lambda: {"with_events": True, "event_raises": True},
    # --- webhooks (delivery faked at the dispatcher) ---------------------------
    "webhook_default_events": lambda: {"webhook_events": ["council.complete", "council.error"]},
    "webhook_all_stream_events": lambda: {
        "webhook_events": [
            "council.deliberation_start",
            "stage1.response",
            "council.stage1.complete",
            "stage2.review",
            "council.stage2.complete",
            "stage3.start",
            "council.complete",
        ],
        "with_progress": False,
    },
    "webhook_and_stream_consumer": lambda: {
        "webhook_events": ["council.complete"],
        "with_events": True,
    },
    # SUSPECTED DEFECT (#781): a run that ends at the deadline or in an
    # unexpected error delivers neither council.complete nor council.error.
    "webhook_deadline": lambda: {
        "gateway": _gw({"stage3": "hang"}),
        "synthesis_deadline": DEADLINE,
        "webhook_events": ["council.complete", "council.error"],
    },
    "webhook_unexpected_error": lambda: {
        "gateway": _gw({"stage3": "raise"}),
        "webhook_events": ["council.complete", "council.error"],
    },
    "bridge_emit_raises": lambda: {"with_events": True, "bridge_fails": ["emit"]},
    # SUSPECTED DEFECT (#781): the L3 start layer event is lost with the bridge.
    "bridge_start_raises": lambda: {"with_events": True, "bridge_fails": ["start"]},
    "bridge_shutdown_raises": lambda: {"with_events": True, "bridge_fails": ["shutdown"]},
}


def _differences(actual, recorded, path=""):
    """One line per differing leaf, so a failure names what changed."""
    if isinstance(actual, dict) and isinstance(recorded, dict):
        out = []
        for key in sorted(set(actual) | set(recorded), key=str):
            if key not in actual:
                out.append(f"{path}/{key}: no longer present")
            elif key not in recorded:
                out.append(f"{path}/{key}: new")
            else:
                out += _differences(actual[key], recorded[key], f"{path}/{key}")
        return out
    if isinstance(actual, list) and isinstance(recorded, list) and len(actual) == len(recorded):
        return [
            line
            for i, (a, r) in enumerate(zip(actual, recorded))
            for line in _differences(a, r, f"{path}[{i}]")
        ]
    if actual != recorded:
        return [f"{path}: now {str(actual)[:120]!r}, recorded {str(recorded)[:120]!r}"]
    return []


def _dump(transcript) -> str:
    return json.dumps(transcript, indent=1, sort_keys=True, ensure_ascii=False) + "\n"


@pytest.mark.parametrize("name", sorted(SCENARIOS))
async def test_scenario_matches_its_recorded_transcript(name, monkeypatch, pinned_config):
    transcript = await run_scenario(monkeypatch, pinned_config, **SCENARIOS[name]())
    path = FIXTURES / f"{name}.json"
    if os.environ.get("UPDATE_CHARACTERISATION"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(_dump(transcript), encoding="utf-8")
    assert path.exists(), f"no recorded transcript for {name}; see the module docstring"
    recorded = json.loads(path.read_text(encoding="utf-8"))
    assert transcript == recorded, "\n".join(_differences(transcript, recorded)[:40])


def test_every_recorded_transcript_has_a_scenario():
    """A fixture nobody reads is a behaviour nobody checks."""
    recorded = {p.stem for p in FIXTURES.glob("*.json")}
    assert recorded == set(SCENARIOS)
