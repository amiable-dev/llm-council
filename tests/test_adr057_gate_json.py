"""ADR-057 D1: `gate --output-format json` is a declared, versioned contract.

One JSON document on stdout for every exit path after the arguments parse, with
a `gate` object whose `outcome` separates "the council reviewed" from "the
council did not run".
"""

import json
import subprocess
import sys
from unittest.mock import MagicMock, patch

import pytest

from llm_council.cli import run_gate
from llm_council.verification import gate_contract
from llm_council.verification.gate_contract import (
    GATE_SCHEMA_VERSION,
    coverage_status,
    derive_outcome,
    load_schema,
)

pytestmark = pytest.mark.usefixtures("gate_resolves_abc1234")


jsonschema = pytest.importorskip("jsonschema")

REVIEWED = "a" * 40
BASE = "b" * 40
HEAD = "c" * 40


def _result(**over):
    base = {
        "verification_id": "v1",
        "verdict": "pass",
        "confidence": 0.9,
        "exit_code": 0,
        "unclear_reason": None,
        "rubric_scores": {},
        "blocking_issues": [],
        "rationale": "r",
        "transcript_location": "/tmp/t",
    }
    base.update(over)
    return base


def _run_json(capsys, result=None, raises=None, shas=(REVIEWED, [BASE, HEAD]), **kwargs):
    async def fake_run_verification(request, store):
        if raises is not None:
            raise raises
        return result

    with (
        patch("llm_council.verification.api.run_verification", fake_run_verification),
        patch("llm_council.verification.transcript.create_transcript_store", MagicMock()),
        patch.object(gate_contract, "resolve_commit", lambda snapshot: shas),
    ):
        code = run_gate(snapshot="abc1234", output_format="json", **kwargs)
    out = capsys.readouterr().out
    doc = json.loads(out)  # exactly one JSON document, nothing else on stdout
    jsonschema.validate(doc, load_schema())
    return code, doc


class TestOutcome:
    @pytest.mark.parametrize(
        "result,expected",
        [
            ({"verdict": "pass"}, ("pass", None)),
            ({"verdict": "fail"}, ("fail", None)),
            ({"verdict": "unclear", "unclear_reason": "low_confidence"},
             ("inconclusive", "low_confidence")),
            ({"verdict": "unclear", "unclear_reason": "incomplete_coverage"},
             ("inconclusive", "incomplete_coverage")),
            ({"verdict": "unclear", "unclear_reason": "infra_failure"},
             ("not_run", "infra_failure")),
            ({"verdict": "unclear", "unclear_reason": "timeout"}, ("not_run", "timeout")),
            ({"verdict": "unclear", "unclear_reason": "chairman_disabled"},
             ("not_run", "chairman_disabled")),
        ],
    )
    def test_mapping(self, result, expected):
        assert derive_outcome(result) == expected

    def test_error_marker_beats_a_verdict(self):
        # Row 2 before rows 3-4: a marker means the council did not run,
        # whatever the verdict field says.
        assert derive_outcome({"verdict": "pass", "error": "input_too_large"}) == (
            "not_run", "input_too_large",
        )

    def test_gate_error_beats_everything(self):
        assert derive_outcome({"verdict": "pass"}, gate_error="gate_exception") == (
            "not_run", "gate_exception",
        )

    @pytest.mark.parametrize(
        "result",
        [
            {"verdict": "unclear"},  # reason missing
            {"verdict": "unclear", "unclear_reason": None},
            {"verdict": "unclear", "unclear_reason": "a_reason_from_the_future"},
            {"verdict": "approved"},  # unknown verdict
            {},
        ],
    )
    def test_unknown_is_not_run(self, result):
        # Fail closed: a value this version does not know never reads as reviewed.
        assert derive_outcome(result)[0] == "not_run"


class TestCoverageStatus:
    def test_no_receipt_is_unknown(self):
        assert coverage_status(None) == "unknown"

    def test_nothing_omitted_is_complete(self):
        assert coverage_status({"reviewed": ["a.py"], "omitted": []}) == "complete"

    def test_acknowledged_reason(self):
        cov = {"omitted": [{"path": "x.png", "reason": "binary", "origin": "changed"}]}
        assert coverage_status(cov) == "acknowledged"

    def test_unacknowledged_reason_is_incomplete(self):
        cov = {"omitted": [{"path": "x.zig", "reason": "non-text", "origin": "changed"}]}
        assert coverage_status(cov) == "incomplete"

    def test_explicit_origin_is_incomplete_even_when_acknowledged(self):
        cov = {"omitted": [{"path": "x.png", "reason": "binary", "origin": "explicit"}]}
        assert coverage_status(cov) == "incomplete"

    def test_computed_whatever_the_verdict(self, capsys):
        # A `fail` is never clamped, so `coverage.clamped` is absent. The status
        # still says the review was incomplete.
        cov = {"omitted": [{"path": "x.zig", "reason": "non-text", "origin": "changed"}]}
        _, doc = _run_json(capsys, _result(verdict="fail", exit_code=1, coverage=cov))
        assert doc["gate"]["coverage_status"] == "incomplete"


class TestGateBlock:
    def test_pass_document(self, capsys):
        from llm_council import __version__

        code, doc = _run_json(capsys, _result(), tier="high")
        assert code == 0
        gate = doc["gate"]
        assert gate["schema_version"] == GATE_SCHEMA_VERSION == 1
        assert gate["core_version"] == __version__
        assert gate["outcome"] == "pass"
        assert gate["outcome_reason"] is None
        assert gate["exit_code"] == code
        assert gate["reviewed_sha"] == REVIEWED
        assert gate["base_sha"] == BASE
        assert gate["head_sha"] == HEAD
        assert gate["tier"] == "high"
        assert gate["coverage_status"] == "unknown"
        # The verify result is unchanged beneath it.
        assert doc["verdict"] == "pass"
        assert doc["verification_id"] == "v1"

    def test_ordinary_commit_has_no_head(self, capsys):
        _, doc = _run_json(capsys, _result(), shas=(REVIEWED, [BASE]))
        assert doc["gate"]["base_sha"] == BASE
        assert doc["gate"]["head_sha"] is None

    def test_octopus_merge_has_no_head(self, capsys):
        _, doc = _run_json(capsys, _result(), shas=(REVIEWED, [BASE, HEAD, "d" * 40]))
        assert doc["gate"]["head_sha"] is None

    def test_named_paths_have_no_base(self, capsys):
        # --file-paths names the subject; no changed set was computed.
        _, doc = _run_json(capsys, _result(), file_paths=["a.py"])
        assert doc["gate"]["base_sha"] is None

    def test_unresolved_commit_is_null_not_a_guess(self, capsys):
        _, doc = _run_json(capsys, _result(), shas=(None, []))
        assert doc["gate"]["reviewed_sha"] is None
        assert doc["gate"]["base_sha"] is None
        assert doc["gate"]["head_sha"] is None

    def test_inconclusive_keeps_exit_2(self, capsys):
        code, doc = _run_json(
            capsys, _result(verdict="unclear", exit_code=2, unclear_reason="low_confidence")
        )
        assert code == 2
        assert doc["gate"]["outcome"] == "inconclusive"

    def test_nothing_reviewed_keeps_exit_3(self, capsys):
        code, doc = _run_json(
            capsys,
            _result(verdict="unclear", exit_code=2, error="no_reviewable_content"),
        )
        assert code == 3
        # The process code. The verify result's own field still says 2.
        assert doc["gate"]["exit_code"] == 3
        assert doc["exit_code"] == 2
        assert doc["gate"]["outcome"] == "not_run"
        assert doc["gate"]["outcome_reason"] == "no_reviewable_content"


class TestExitCodeFollowsTheOutcome:
    """The result's own `exit_code` is not trusted (council review of T1)."""

    def test_fail_verdict_with_a_zero_exit_code_does_not_exit_zero(self, capsys):
        code, doc = _run_json(capsys, _result(verdict="fail", exit_code=0))
        assert code == 1
        assert doc["gate"]["exit_code"] == 1

    def test_error_marker_with_a_zero_exit_code_does_not_exit_zero(self, capsys):
        code, doc = _run_json(capsys, _result(verdict="pass", exit_code=0, error="input_too_large"))
        assert code == 2
        assert doc["gate"]["outcome"] == "not_run"

    def test_unknown_verdict_does_not_exit_zero(self, capsys):
        code, doc = _run_json(capsys, _result(verdict="approved", exit_code=0))
        assert code == 2
        assert doc["verdict"] == "unclear"  # normalised so the document validates

    def test_error_only_result_is_still_a_valid_document(self, capsys):
        code, doc = _run_json(capsys, {"error": "snapshot_resolution_failed"})
        assert code == 2
        assert doc["gate"]["outcome_reason"] == "snapshot_resolution_failed"

    def test_text_mode_uses_the_same_rule(self):
        async def fake(request, store):
            return _result(verdict="fail", exit_code=0)

        with (
            patch("llm_council.verification.api.run_verification", fake),
            patch("llm_council.verification.transcript.create_transcript_store", MagicMock()),
        ):
            assert run_gate(snapshot="abc1234") == 1


class TestEveryExitPathPrintsJson:
    """F10: these paths used to print nothing and return 2."""

    def test_exception(self, capsys):
        code, doc = _run_json(capsys, raises=RuntimeError("secret detail"))
        assert code == 2
        assert doc["gate"]["outcome"] == "not_run"
        assert doc["gate"]["outcome_reason"] == "gate_exception"
        assert doc["error"] == "gate_exception"
        # The exception text goes to stderr for the operator, not into a
        # document that may be uploaded as an artifact.
        assert "secret detail" not in json.dumps(doc)

    def test_coverage_policy_refused(self, capsys, monkeypatch):
        monkeypatch.setenv("LLM_COUNCIL_COVERAGE_POLICY", "warn")
        with patch.object(gate_contract, "resolve_commit", lambda s: (REVIEWED, [BASE])):
            code = run_gate(snapshot="abc1234", output_format="json")
        doc = json.loads(capsys.readouterr().out)
        jsonschema.validate(doc, load_schema())
        assert code == 2
        assert doc["gate"]["outcome"] == "not_run"
        assert doc["gate"]["outcome_reason"] == "coverage_policy_refused"

    def test_dependency_missing(self, capsys):
        import builtins

        real_import = builtins.__import__

        def no_fastapi(name, *a, **k):
            if name == "fastapi":
                raise ImportError("no fastapi")
            return real_import(name, *a, **k)

        with (
            patch.object(builtins, "__import__", no_fastapi),
            patch.object(gate_contract, "resolve_commit", lambda s: (REVIEWED, [BASE])),
        ):
            code = run_gate(snapshot="abc1234", output_format="json")
        doc = json.loads(capsys.readouterr().out)
        jsonschema.validate(doc, load_schema())
        assert code == 2
        assert doc["gate"]["outcome_reason"] == "dependency_missing"


class TestTextModeUnchanged:
    def test_no_gate_block_in_text(self, capsys):
        async def fake_run_verification(request, store):
            return _result()

        with (
            patch("llm_council.verification.api.run_verification", fake_run_verification),
            patch("llm_council.verification.transcript.create_transcript_store", MagicMock()),
        ):
            code = run_gate(snapshot="abc1234")
        out = capsys.readouterr().out
        assert code == 0
        assert "schema_version" not in out

    def test_exception_in_text_mode_prints_no_json(self, capsys):
        async def boom(request, store):
            raise RuntimeError("x")

        with (
            patch("llm_council.verification.api.run_verification", boom),
            patch("llm_council.verification.transcript.create_transcript_store", MagicMock()),
        ):
            code = run_gate(snapshot="abc1234")
        assert code == 2
        assert capsys.readouterr().out == ""


class TestSchema:
    def test_schema_is_valid(self):
        jsonschema.Draft202012Validator.check_schema(load_schema())

    def test_not_applicable_document_validates(self):
        # ADR-057 D4: written by the action, in this same schema, with no
        # verify fields.
        doc = {
            "gate": {
                "schema_version": 1,
                "core_version": None,
                "outcome": "not_applicable",
                "outcome_reason": "draft",
                "reviewed_sha": None,
                "base_sha": BASE,
                "head_sha": HEAD,
                "ignore_source": None,
                "tier": None,
                "coverage_status": "unknown",
            }
        }
        jsonschema.validate(doc, load_schema())

    def test_reviewed_outcome_requires_the_verify_fields(self):
        doc = {
            "gate": {
                "schema_version": 1, "core_version": "1.2.0", "outcome": "pass",
                "outcome_reason": None, "exit_code": 0, "reviewed_sha": REVIEWED, "base_sha": BASE,
                "head_sha": None, "ignore_source": REVIEWED, "tier": "high",
                "coverage_status": "complete",
            }
        }
        with pytest.raises(jsonschema.ValidationError):
            jsonschema.validate(doc, load_schema())

    def test_contradictions_are_rejected(self):
        schema = load_schema()
        gate = {
            "schema_version": 1, "core_version": "1.2.0", "outcome": "pass",
            "outcome_reason": None, "exit_code": 0, "reviewed_sha": REVIEWED, "base_sha": BASE,
            "head_sha": None, "ignore_source": REVIEWED, "tier": "high",
            "coverage_status": "complete",
        }
        ok = {"verification_id": "v", "verdict": "pass", "exit_code": 0, "gate": gate}
        jsonschema.validate(ok, schema)
        for bad in (
            {**ok, "gate": {**gate, "exit_code": 1}},  # pass that exits 1
            {**ok, "verdict": "fail"},  # outcome pass over verdict fail
            {**ok, "gate": {**gate, "outcome": "inconclusive", "outcome_reason": "low_confidence",
                            "exit_code": 2}},  # inconclusive over verdict pass
            {**ok, "verdict": "unclear",
             "gate": {**gate, "outcome": "not_run", "exit_code": 0}},  # not_run that exits 0
        ):
            with pytest.raises(jsonschema.ValidationError):
                jsonschema.validate(bad, schema)

    def test_unknown_outcome_is_rejected(self):
        doc = {"gate": {"schema_version": 1, "outcome": "maybe"}}
        with pytest.raises(jsonschema.ValidationError):
            jsonschema.validate(doc, load_schema())


class TestResolveCommit:
    def test_rejects_non_hex_without_calling_git(self):
        with patch.object(gate_contract, "_rev_list_parents") as launch:
            assert gate_contract.resolve_commit("--upload-pack=x") == (None, [])
        launch.assert_not_called()

    def test_resolves_head_of_this_repo(self):
        head = subprocess.run(
            ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True
        ).stdout.strip()
        sha, parents = gate_contract.resolve_commit(head[:12])
        assert sha == head
        assert all(len(p) == 40 for p in parents)

    def test_a_hung_git_is_killed_and_reaped(self):
        import asyncio

        class Hung:
            returncode = None
            killed = waited = False

            async def communicate(self):
                await asyncio.sleep(3600)

            def kill(self):
                self.killed = True

            async def wait(self):
                self.waited = True

        proc = Hung()

        async def fake_spawn(*a, **k):
            return proc

        async def instant_timeout(coro, timeout):
            coro.close()
            raise asyncio.TimeoutError

        with (
            patch("llm_council.verification.git_exec.spawn_git", fake_spawn),
            patch.object(gate_contract.asyncio, "wait_for", instant_timeout),
        ):
            assert gate_contract.resolve_commit("abc12345") == (None, [])
        assert proc.killed and proc.waited

    def test_malformed_git_output_is_none(self):
        async def junk(snapshot):
            return "a" * 40 + " not-a-sha\n"

        with patch.object(gate_contract, "_rev_list_parents", junk):
            assert gate_contract.resolve_commit("abc12345") == (None, [])

    def test_unknown_commit_is_none(self):
        assert gate_contract.resolve_commit("0" * 40) == (None, [])


class TestSubprocess:
    """The installed entry point, not `run_gate`: what a CI step actually runs."""

    def _gate(self, *args):
        return subprocess.run(
            [sys.executable, "-m", "llm_council.cli", "gate", *args],
            capture_output=True, text=True, timeout=120,
        )

    def test_unknown_snapshot_is_one_json_document(self):
        proc = self._gate("--snapshot", "0" * 40, "--output-format", "json")
        doc = json.loads(proc.stdout)
        jsonschema.validate(doc, load_schema())
        assert proc.returncode == 2
        assert doc["gate"]["outcome_reason"] == "invalid_snapshot"
        assert doc["gate"]["reviewed_sha"] is None

    def test_argument_error_prints_nothing_on_stdout(self):
        # Outside the contract's scope, and documented as such: a consumer
        # reads empty stdout as not_run.
        proc = self._gate("--output-format", "json")  # --snapshot missing
        assert proc.returncode == 2
        assert proc.stdout == ""

    def test_early_failure_is_one_json_document(self, monkeypatch):
        monkeypatch.setenv("LLM_COUNCIL_COVERAGE_POLICY", "warn")
        head = subprocess.run(
            ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True
        ).stdout.strip()
        proc = self._gate("--snapshot", head, "--output-format", "json")
        doc = json.loads(proc.stdout)
        jsonschema.validate(doc, load_schema())
        assert proc.returncode == 2
        assert doc["gate"]["outcome_reason"] == "coverage_policy_refused"
