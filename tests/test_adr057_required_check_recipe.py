"""ADR-057 D5: this repository's gate workflow follows the required-check
recipe. Each test names the way a gate goes quietly green, or never reports."""

import pathlib
import re

import yaml

REPO = pathlib.Path(__file__).resolve().parent.parent
WORKFLOW = REPO / ".github/workflows/council-gate.yml"
GUIDE = REPO / "docs/guides/gate-required-check.md"


def _workflow():
    return yaml.safe_load(WORKFLOW.read_text())


def _triggers(workflow):
    # PyYAML reads the key `on` as the boolean True.
    return workflow.get("on", workflow.get(True))


def _gate_step(workflow):
    steps = workflow["jobs"]["quality-gate"]["steps"]
    return next(s for s in steps if "llm-council-action" in str(s.get("uses", "")))


def test_the_trigger_has_no_path_filter():
    # A required check on a job that a path filter skips never reports.
    assert "paths" not in _triggers(_workflow())["pull_request"]
    assert "paths-ignore" not in _triggers(_workflow())["pull_request"]


def test_the_job_always_runs():
    assert "if" not in _workflow()["jobs"]["quality-gate"]


def test_a_pr_leaving_draft_is_reviewed():
    assert "ready_for_review" in _triggers(_workflow())["pull_request"]["types"]


def test_no_pull_request_target():
    assert "pull_request_target" not in _triggers(_workflow())


def test_drafts_and_unrelated_changes_are_decided_by_the_action():
    gate = _gate_step(_workflow())
    assert gate["with"]["skip-draft"] is True
    assert "src/**" in gate["with"]["paths"]


def test_the_gate_step_is_unconditional_and_a_missing_key_is_not_skipped():
    workflow = _workflow()
    assert "if" not in _gate_step(workflow)
    assert "has_key" not in WORKFLOW.read_text()


def test_an_unsure_council_is_not_a_pass():
    gate = _gate_step(_workflow())
    assert gate["with"].get("unclear-policy", "fail") == "fail"
    assert "fail-on-unclear" not in gate["with"]


def test_the_action_is_pinned_to_a_commit():
    assert re.search(r"llm-council-action@[0-9a-f]{40}$", _gate_step(_workflow())["uses"])


def test_the_result_is_uploaded_for_readers_outside_the_workflow():
    assert _gate_step(_workflow())["with"]["upload-result"] is True


def test_the_guide_states_the_recipe():
    text = GUIDE.read_text()
    for needle in (
        "ready_for_review",
        "skip-draft",
        "not_applicable",
        "pull_request_target",
        "Dependabot",
        "fork",
        "upload-result",
        "head_sha",
        "base_sha",
        "fetch-depth: 0",
    ):
        assert needle in text, needle
