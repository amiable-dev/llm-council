"""Characterisation of the MCP `consult_council` tool, before it is broken up (#720).

`consult_council` (complexity 34, in a 46K file) validates its arguments, picks
a tier, prepares evidence, calls the orchestrator and renders the answer. These
tests pin all of that as it behaves TODAY, so the split can be checked against
it. They assert no opinion on whether the behaviour is right.

The orchestrator is replaced by a fake that returns a scripted result. The
scripted results are the ones recorded from the real orchestrator in
`fixtures/fallback_orchestrator/`, so their shape is the real shape; a scenario
then overlays the few fields it is about. Each transcript records the arguments
the tool passed to the orchestrator, the progress it forwarded, and its output.

To re-record after an INTENDED change:

    UPDATE_CHARACTERISATION=1 pytest tests/test_characterise_consult_council.py

then review the diff of the fixture files like any other code change.
"""

import copy
import json
import os
import re
from pathlib import Path
from unittest.mock import patch

import pytest

from fallback_harness import pinned_config  # noqa: F401  (fixture)

FIXTURES = Path(__file__).parent / "fixtures" / "consult_council"
ORCHESTRATED = Path(__file__).parent / "fixtures" / "fallback_orchestrator"


def _orchestrated(name, **metadata):
    """A result the real orchestrator produced, with some metadata overlaid."""
    result = copy.deepcopy(json.loads((ORCHESTRATED / f"{name}.json").read_text())["result"])
    result["metadata"].update(metadata)
    return result


def _failed_model_with_text():
    """One model failed, yet its record still carries response text."""
    result = _orchestrated("stage1_one_model_fails")
    result["model_responses"]["test/beta"]["response"] = "Text from a model that failed."
    return result


def _evidence(n=1, size=40, **extra):
    return [
        {"source": f"tool@1.{i}", "content": f"finding {i} " + "x" * size, **extra}
        for i in range(n)
    ]


QUALITY = {
    "core": {
        "consensus_strength": 0.82,
        "deliberation_depth": 0.4,
        "synthesis_attribution": {
            "grounded": True,
            "max_source_alignment": 0.91,
            "hallucination_risk": 0.1,
        },
    },
    "quality_alerts": [],
}
QUALITY_BAD = {
    "core": {
        "consensus_strength": 0.0,
        "deliberation_depth": 1.0,
        "synthesis_attribution": {
            "grounded": False,
            "max_source_alignment": 0.2,
            "hallucination_risk": 0.7,
        },
    },
    "quality_alerts": ["low_consensus", "ungrounded"],
}

#: name -> {"args": consult_council kwargs, "result": orchestrator result,
#:          "ctx": None | "ok" | "raises"}
SCENARIOS = {
    # --- argument handling, before anything is spent ---
    "invalid_on_partial": {"args": {"on_partial": "strict"}},
    "invalid_evidence": {"args": {"evidence": [{"content": "no source"}]}},
    "unknown_verdict_type_falls_back": {"args": {"verdict_type": "maybe"}},
    "verdict_type_is_case_insensitive": {"args": {"verdict_type": "BINARY"}},
    "unknown_confidence_falls_back_to_high": {"args": {"confidence": "extreme"}},
    "tier_quick": {"args": {"confidence": "quick"}},
    "tier_balanced": {"args": {"confidence": "balanced"}},
    "tier_reasoning": {"args": {"confidence": "reasoning"}},
    "include_dissent_is_passed_on": {"args": {"include_dissent": True}},
    # --- progress bridge ---
    "progress_reaches_the_client": {"ctx": "ok"},
    "progress_client_raises": {"ctx": "raises"},
    # --- a complete council ---
    "complete": {},
    "complete_with_details": {"args": {"include_details": True}},
    "complete_with_tier_line": {"result": _orchestrated("models_from_tier")},
    "complete_reviewers_all_failed": {"result": _orchestrated("stage2_all_reviewers_fail")},
    "complete_many_rankings_shows_five": {
        "result": _orchestrated(
            "complete",
            aggregate_rankings=[{"model": "m/unscored"}]
            + [{"model": f"m/{i}", "borda_score": 6 - i} for i in range(7)],
        )
    },
    "complete_no_usage": {"result": _orchestrated("complete", usage=None)},
    "empty_result": {"result": {}},
    # --- an incomplete council, under each on_partial policy ---
    "partial_synthesise": {"result": _orchestrated("stage1_one_model_fails")},
    "partial_synthesise_with_details": {
        "result": _orchestrated("stage1_one_model_fails"),
        "args": {"include_details": True},
    },
    "partial_error": {
        "result": _orchestrated("stage1_one_model_fails"),
        "args": {"on_partial": "error"},
    },
    "partial_return_raw": {
        "result": _orchestrated("stage1_one_model_fails"),
        "args": {"on_partial": "return_raw"},
    },
    "partial_with_tier_has_no_tier_line": {
        "result": _orchestrated("stage1_one_model_fails", tier="high"),
    },
    "partial_details_skip_a_failed_models_text": {
        "result": _failed_model_with_text(),
        "args": {"include_details": True},
    },
    "deadline_synthesise": {"result": _orchestrated("deadline_in_stage2_batch")},
    "deadline_error": {
        "result": _orchestrated("deadline_in_stage2_batch"),
        "args": {"on_partial": "error"},
    },
    "deadline_return_raw": {
        "result": _orchestrated("deadline_in_stage2_batch"),
        "args": {"on_partial": "return_raw"},
    },
    "deadline_with_details": {
        "result": _orchestrated("deadline_in_stage2_batch"),
        "args": {"include_details": True},
    },
    "deadline_one_answer": {"result": _orchestrated("deadline_in_stage1_one_answered")},
    "deadline_single_model_raw": {"result": _orchestrated("deadline_quick_synthesis_fails")},
    "failed_synthesise": {"result": _orchestrated("stage1_all_models_fail")},
    "failed_error": {
        "result": _orchestrated("stage1_all_models_fail"),
        "args": {"on_partial": "error"},
    },
    "failed_return_raw": {
        "result": _orchestrated("stage1_all_models_fail"),
        "args": {"on_partial": "return_raw"},
    },
    "complete_ignores_on_partial_error": {"args": {"on_partial": "error"}},
    # --- verdicts ---
    "verdict_binary": {
        "result": _orchestrated("verdict_binary"),
        "args": {"verdict_type": "binary"},
    },
    "verdict_deadlocked": {
        "result": _orchestrated("verdict_binary_deadlock"),
        "args": {"verdict_type": "binary"},
    },
    "verdict_unparseable": {
        "result": _orchestrated("verdict_binary_unparseable"),
        "args": {"verdict_type": "binary"},
    },
    "verdict_with_dissent": {
        "result": _orchestrated("dissent_binary"),
        "args": {"verdict_type": "binary", "include_dissent": True},
    },
    "verdict_missing_fields": {"result": _orchestrated("complete", verdict={"deadlocked": False})},
    # --- dissent in the default verdict type ---
    "dissent_found": {
        "result": _orchestrated("dissent_synthesis"),
        "args": {"include_dissent": True},
    },
    "dissent_none_found": {
        "result": _orchestrated("dissent_requested_none_found"),
        "args": {"include_dissent": True},
    },
    "dissent_no_peer_review": {
        "result": _orchestrated("deadline_in_stage2_batch"),
        "args": {"include_dissent": True},
    },
    "dissent_present_but_not_requested": {"result": _orchestrated("dissent_synthesis")},
    # --- quality metrics (set by nothing on this path today; see the PR) ---
    "quality_metrics": {"result": _orchestrated("complete", quality_metrics=QUALITY)},
    "quality_metrics_alerts_and_risk": {
        "result": _orchestrated("complete", quality_metrics=QUALITY_BAD)
    },
    "quality_metrics_without_attribution": {
        "result": _orchestrated("complete", quality_metrics={"core": {"consensus_strength": 0.55}})
    },
    # --- evidence ---
    "evidence_rendered": {"args": {"evidence": _evidence(2)}},
    "evidence_blocking_is_downgraded": {"args": {"evidence": _evidence(1, strength="blocking")}},
    "evidence_dropped_over_budget": {
        "args": {"confidence": "quick", "evidence": _evidence(3, size=900)}
    },
    "evidence_with_partial_error": {
        "result": _orchestrated("stage1_one_model_fails"),
        "args": {"on_partial": "error", "evidence": _evidence(1)},
    },
    "evidence_empty_list": {"args": {"evidence": []}},
}


class _Ctx:
    def __init__(self, raises):
        self.raises = raises
        self.calls = []

    async def report_progress(self, step, total, message):
        self.calls.append([step, total, message])
        if self.raises:
            raise RuntimeError("client went away")


async def _run(scenario):
    from llm_council import mcp_server

    call = {}

    async def fake_orchestrator(query, **kwargs):
        on_progress = kwargs.pop("on_progress")
        tier_contract = kwargs.pop("tier_contract")
        verdict_type = kwargs.pop("verdict_type")
        call.update(
            query=query,
            tier=tier_contract.tier,
            tier_deadline_ms=tier_contract.deadline_ms,
            verdict_type=verdict_type.value,
            **kwargs,
        )
        await on_progress(1, 3, "Stage 1: one responded")
        return copy.deepcopy(scenario.get("result", _orchestrated("complete")))

    ctx = None if scenario.get("ctx") is None else _Ctx(scenario["ctx"] == "raises")
    with patch.object(mcp_server, "run_council_with_fallback", fake_orchestrator):
        output = await mcp_server.consult_council(
            "What should we do?", ctx=ctx, **scenario.get("args", {})
        )
    # pydantic puts its own version in the link at the end of an error message.
    output = re.sub(r"errors\.pydantic\.dev/[^/]+/", "errors.pydantic.dev/<version>/", output)
    return {
        "orchestrator_call": call or None,
        "progress": None if ctx is None else ctx.calls,
        "output": output.split("\n"),
    }


def _dump(transcript):
    return json.dumps(transcript, indent=1, sort_keys=True, ensure_ascii=False) + "\n"


def _differences(actual, recorded):
    out = []
    for key in ("orchestrator_call", "progress"):
        if actual[key] != recorded[key]:
            out.append(f"{key}: now {actual[key]!r}, recorded {recorded[key]!r}")
    a, r = actual["output"], recorded["output"]
    for i in range(max(len(a), len(r))):
        now = a[i] if i < len(a) else "<no line>"
        was = r[i] if i < len(r) else "<no line>"
        if now != was:
            out.append(f"output line {i + 1}: now {now[:110]!r}, recorded {was[:110]!r}")
    return out


@pytest.mark.parametrize("name", sorted(SCENARIOS))
async def test_scenario_matches_its_recorded_transcript(name, pinned_config):  # noqa: F811
    transcript = json.loads(_dump(await _run(SCENARIOS[name])))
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
