"""#838 (option 4): say plainly how much of the change the council read.

A verdict over one file of eleven used to look like any other verdict: the
coverage status read "acknowledged" and the file list was further down. And a
file cut to fit the input was listed as reviewed, with the cut recorded only
in a warning sentence, so "1 of 7 files reviewed" could be true while none of
the changed lines were in what was read (this repository's PR #863).

Nothing here changes a verdict. It adds one receipt field, one line of text
and one object in the gate document.
"""

import json
from typing import Dict
from unittest.mock import AsyncMock, MagicMock, patch

import jsonschema
import pytest

from llm_council.cli import run_gate
from llm_council.verification import file_ops, gate_contract
from llm_council.verification.coverage_summary import counts, summary_line
from llm_council.verification.formatting import format_verification_result
from llm_council.verification.gate_contract import load_schema
from llm_council.verification.schemas import CoverageReport
from llm_council.verification.subject_budget import assemble_subject, coverage_receipt


def _fetcher(files: Dict[str, str]):
    async def fetch(snapshot_id, path, max_file_chars=None):
        return files[path], False

    return fetch


async def _receipt(files: Dict[str, str], tier="balanced") -> dict:
    """The receipt as the real fetch-and-fit path builds it."""

    async def expand(snapshot_id, paths):
        return list(paths), False, [], []

    with (
        patch.object(file_ops, "_fetch_file_at_commit_async", side_effect=_fetcher(files)),
        patch.object(file_ops, "_expand_target_paths", side_effect=expand),
        patch.object(file_ops, "_get_git_root_async", new_callable=AsyncMock, return_value="/r"),
    ):
        _, meta = await file_ops._fetch_files_for_verification_async_with_metadata(
            "abc123", list(files), tier=tier
        )
    return meta["coverage"]


# This repository's PR #863: one source file larger than the whole input, and
# six more files behind it.
PR_863 = {
    "src/llm_council/mcp_server.py": "m" * 34_000,
    "src/llm_council/verification/mcp_errors.py": "e" * 3_000,
    "tests/test_a.py": "t" * 6_000,
    "tests/test_b.py": "t" * 200,
    "CHANGELOG.md": "c" * 90_000,
    "CLAUDE.md": "c" * 90_000,
    "docs/guides/verify.md": "d" * 40_000,
}

# PR #826's shape: the first file fits whole and fills most of the input.
PR_826 = {"bench/harness.py": "h" * 27_000, **{f"src/f{i}.py": "x" * 9_000 for i in range(10)}}


class TestTheReceiptRecordsAFileReadInPart:
    async def test_a_cut_file_is_reviewed_and_marked_partial(self):
        receipt = await _receipt(PR_863)
        assert receipt["reviewed"] == ["src/llm_council/mcp_server.py"]
        assert receipt["partially_reviewed"] == ["src/llm_council/mcp_server.py"]
        assert receipt["conservation_ok"] is True

    async def test_a_file_that_fits_whole_is_not_partial(self):
        receipt = await _receipt(PR_826)
        assert receipt["reviewed"] == ["bench/harness.py"]
        assert receipt["partially_reviewed"] == []

    async def test_a_file_the_fetch_cut_is_partial_too(self):
        async def fetch(snapshot_id, path, max_file_chars=None):
            return "x" * 100, True  # the per-file limit cut it before fitting

        cut: list = []
        await assemble_subject("abc", ["src/a.py"], "balanced", fetch, cut=cut)
        assert cut == ["src/a.py"]

    async def test_the_fitter_still_returns_three_values(self):
        """Callers unpack three; the cut files go to a list the caller passes."""
        out = await assemble_subject("abc", ["a.py"], "balanced", _fetcher({"a.py": "x"}))
        assert len(out) == 3

    async def test_partial_is_always_a_subset_of_reviewed(self):
        receipt = coverage_receipt(None, ["a.py", "b.py"], [], False, ["b.py"], partial=["b.py"])
        assert receipt["reviewed"] == ["a.py"]
        assert receipt["partially_reviewed"] == []

    async def test_the_response_model_carries_it(self):
        receipt = await _receipt(PR_863)
        model = CoverageReport(**receipt)
        assert model.partially_reviewed == ["src/llm_council/mcp_server.py"]
        assert CoverageReport().partially_reviewed == []


class TestCounts:
    async def test_pr_863(self):
        assert counts(await _receipt(PR_863)) == {
            "total": 7,
            "reviewed": 1,
            "reviewed_in_full": 0,
            "reviewed_in_part": 1,
            "did_not_fit": 6,
            "skipped": 0,
        }

    async def test_pr_826(self):
        assert counts(await _receipt(PR_826)) == {
            "total": 11,
            "reviewed": 1,
            "reviewed_in_full": 1,
            "reviewed_in_part": 0,
            "did_not_fit": 10,
            "skipped": 0,
        }

    async def test_skipped_is_everything_omitted_for_another_reason(self):
        cov = {
            "reviewed": ["a.py"],
            "omitted": [
                {"path": "x.png", "reason": "binary", "origin": "discovered"},
                {"path": ".env", "reason": "denied_secret", "origin": "discovered"},
                {"path": "big.py", "reason": "too_large", "origin": "discovered"},
            ],
        }
        c = counts(cov)
        assert (c["total"], c["did_not_fit"], c["skipped"]) == (4, 1, 2)

    @pytest.mark.parametrize("coverage", [None, {}, "x", []])
    async def test_no_receipt_is_none_never_zeros(self, coverage):
        assert counts(coverage) is None
        assert summary_line(coverage) is None

    async def test_a_receipt_from_before_this_field_counts_no_partial(self):
        c = counts({"reviewed": ["a.py"], "omitted": []})
        assert c["reviewed_in_part"] == 0 and c["reviewed_in_full"] == 1

    async def test_a_malformed_receipt_does_not_raise(self):
        c = counts({"reviewed": "nope", "omitted": [1, None], "partially_reviewed": 7})
        assert c == {
            "total": 0,
            "reviewed": 0,
            "reviewed_in_full": 0,
            "reviewed_in_part": 0,
            "did_not_fit": 0,
            "skipped": 0,
        }


class TestTheLine:
    async def test_pr_863_says_none_was_read_in_full(self):
        line = summary_line(await _receipt(PR_863))
        assert "1 of 7 files" in line
        assert "0 in full" in line and "1 only in part" in line
        assert "6 did not fit" in line

    async def test_pr_826(self):
        line = summary_line(await _receipt(PR_826))
        assert "1 of 11 files" in line and "10 did not fit" in line
        assert "in part" not in line

    async def test_everything_read_is_said_briefly(self):
        line = summary_line({"reviewed": ["a.py", "b.py"], "omitted": []})
        assert "all 2 files" in line
        assert "did not fit" not in line and "skipped" not in line

    async def test_skipped_files_are_named_apart_from_files_that_did_not_fit(self):
        cov = {
            "reviewed": ["a.py"],
            "omitted": [{"path": "x.png", "reason": "binary", "origin": "discovered"}],
        }
        line = summary_line(cov)
        assert "1 skipped" in line and "did not fit" not in line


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


class TestTheTextOutput:
    async def test_the_line_comes_before_the_scores(self):
        text = format_verification_result(_result(coverage=await _receipt(PR_826)))
        assert "1 of 11 files" in text
        assert text.index("1 of 11 files") < text.index("| Metric | Value |")

    async def test_the_file_list_is_unchanged(self):
        text = format_verification_result(_result(coverage=await _receipt(PR_826)))
        assert "### Files reviewed (1)" in text
        assert "**Omitted (10)**" in text

    async def test_a_cut_file_is_marked_in_the_list(self):
        text = format_verification_result(_result(coverage=await _receipt(PR_863)))
        assert "- src/llm_council/mcp_server.py (only in part)" in text

    async def test_a_run_that_did_not_happen_shows_it_too(self):
        result = _result(error="input_too_large", coverage=await _receipt(PR_826))
        assert "1 of 11 files" in format_verification_result(result)

    async def test_no_receipt_no_line(self):
        assert "Read by the council" not in format_verification_result(_result())


def _gate_json(capsys, result):
    async def fake_run_verification(request, store):
        return result

    with (
        patch("llm_council.verification.api.run_verification", fake_run_verification),
        patch("llm_council.verification.transcript.create_transcript_store", MagicMock()),
        patch.object(gate_contract, "resolve_commit", lambda s: ("a" * 40, ["b" * 40, "c" * 40])),
    ):
        run_gate(snapshot="abc1234", output_format="json")
    doc = json.loads(capsys.readouterr().out)
    jsonschema.validate(doc, load_schema())
    return doc


class TestTheGateDocument:
    def test_files_carries_the_counts(self, capsys):
        import asyncio

        receipt = asyncio.run(_receipt(PR_863))
        doc = _gate_json(capsys, _result(coverage=receipt))
        assert doc["gate"]["files"] == counts(receipt)
        # Beside the status, not in place of it (the paths here were named by
        # the caller, so the status is the clamp's own answer for that).
        assert doc["gate"]["coverage_status"] == "incomplete"

    def test_no_receipt_is_null(self, capsys):
        assert _gate_json(capsys, _result())["gate"]["files"] is None

    def test_the_schema_rejects_a_negative_count(self):
        schema = load_schema()
        files = schema["properties"]["gate"]["properties"]["files"]
        with pytest.raises(jsonschema.ValidationError):
            jsonschema.validate({"total": -1}, files)

    def test_files_is_not_required(self):
        """An older core's document, without the field, still validates."""
        assert "files" not in load_schema()["properties"]["gate"]["required"]
