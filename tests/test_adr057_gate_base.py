"""ADR-057 D2: `gate --base`, and the ignore file read from the base.

Two problems, one mechanism.

1. A consumer that keys on the PR head SHA could only pass that SHA as the
   snapshot, and discovery then reviewed the LAST commit of the PR (#704's
   quieter trap). `--base` makes the changed set `merge-base(base, snapshot)..
   snapshot`: the whole PR, reviewed at the head.
2. The ignore file was read from the commit under review, and `ignored` is an
   acknowledged omission. So a PR could add an ignore line for a file it
   changes and still pass. `gate` now reads the ignore file from the base: a
   commit the PR does not write.

`verify` (MCP, HTTP) is unchanged; the tests pin that too.
"""

import asyncio
import json
import pathlib
import subprocess
from unittest.mock import MagicMock, patch

import pytest

from llm_council.cli import run_gate
from llm_council.verification import file_ops, gate_contract, git_queries
from llm_council.verification.gate_subject import (
    GateSubject,
    clear_gate_subject,
    get_gate_subject,
    set_gate_subject,
)


def _git(repo: pathlib.Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=repo, capture_output=True, text=True, check=True
    ).stdout.strip()


def _commit(repo, message):
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", message)
    return _git(repo, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """A PR whose last commit hides one of its own files behind `.llmignore`.

    main:    root (app.py, notes.txt; `.llmignore` ignores notes.txt)
             -> main_tip (unrelated.py)
    feature: root -> c1 (edits app.py) -> head (adds hidden.py, and adds
             `hidden.py` to `.llmignore`)
    merge:   main_tip + head, like refs/pull/N/merge
    """
    r = tmp_path / "pr"
    r.mkdir()
    _git(r, "init", "-q", "-b", "main", ".")
    _git(r, "config", "user.email", "t@t")
    _git(r, "config", "user.name", "t")
    (r / "app.py").write_text("a = 1\n")
    (r / "notes.txt").write_text("notes\n")
    (r / ".llmignore").write_text("notes.txt\n")
    root = _commit(r, "root")

    _git(r, "checkout", "-qb", "feature")
    (r / "app.py").write_text("a = 2\n")
    (r / "notes.txt").write_text("notes, edited\n")
    c1 = _commit(r, "edit app")
    (r / "hidden.py").write_text("backdoor = True\n")
    (r / ".llmignore").write_text("notes.txt\nhidden.py\n")
    head = _commit(r, "add a file and hide it")

    _git(r, "checkout", "-q", "main")
    (r / "unrelated.py").write_text("c = 3\n")
    main_tip = _commit(r, "main moved on")
    _git(r, "merge", "-q", "--no-ff", "-m", "merge feature", "feature")
    merge = _git(r, "rev-parse", "HEAD")

    monkeypatch.setattr(git_queries, "_cached_git_root", str(r))
    monkeypatch.chdir(r)
    clear_gate_subject()
    yield {"root": root, "c1": c1, "head": head, "main_tip": main_tip, "merge": merge}
    clear_gate_subject()


def _discover(sha, subject=None):
    async def go():
        if subject is not None:
            set_gate_subject(subject)
        return await file_ops._fetch_files_for_verification_async_with_metadata(sha, None)

    _content, meta = asyncio.run(go())
    return meta


def _reviewed(meta):
    return set(meta["expanded_paths"])


class TestIgnoreFileComesFromTheBase:
    def test_a_pr_cannot_hide_its_own_file(self, repo):
        meta = _discover(repo["merge"], GateSubject(ignore_from=repo["main_tip"]))
        assert "hidden.py" in _reviewed(meta), (
            "the PR added hidden.py to .llmignore in the same PR; the gate must "
            "read the ignore file from the base, where that line does not exist"
        )

    def test_the_changed_ignore_file_is_itself_reviewed(self, repo):
        meta = _discover(repo["merge"], GateSubject(ignore_from=repo["main_tip"]))
        assert ".llmignore" in _reviewed(meta)

    def test_the_base_ignore_file_still_applies(self, repo):
        meta = _discover(repo["merge"], GateSubject(ignore_from=repo["main_tip"]))
        assert "notes.txt" not in _reviewed(meta)
        ignored = [o for o in meta["coverage"]["omitted"] if o["reason"] == "ignored"]
        assert [o["path"] for o in ignored] == ["notes.txt"]

    def test_verify_without_a_gate_subject_is_unchanged(self, repo):
        # MCP/HTTP verify publishes no subject: the snapshot's own ignore file
        # is used, exactly as before.
        meta = _discover(repo["merge"])
        assert "hidden.py" not in _reviewed(meta)


class TestBaseSelectsTheChangedSet:
    def test_head_with_base_reviews_the_whole_pr(self, repo):
        meta = _discover(
            repo["head"], GateSubject(diff_base=repo["root"], ignore_from=repo["root"])
        )
        assert {"app.py", "hidden.py"} <= _reviewed(meta)
        assert "unrelated.py" not in _reviewed(meta)

    def test_head_without_base_reviews_one_commit(self, repo):
        # The trap `--base` exists to close. Pinned so it is a known limit.
        assert "app.py" not in _reviewed(_discover(repo["head"]))

    def test_a_base_that_cannot_be_diffed_reviews_nothing(self, repo):
        # No fallback to another base: an unusable base must not turn into
        # "review whatever the default would have".
        meta = _discover(repo["head"], GateSubject(diff_base="0" * 40))
        assert meta["expanded_paths"] == []
        assert any("base" in w for w in meta["expansion_warnings"])


class TestResolveSubject:
    def test_default_path_uses_the_first_parent(self, repo):
        s = gate_contract.resolve_subject(repo["merge"], None, None)
        assert s.error is None
        assert s.reviewed_sha == repo["merge"]
        assert s.base_sha == repo["main_tip"]
        assert s.head_sha == repo["head"]
        assert s.ignore_from == repo["main_tip"]
        assert s.diff_base is None  # discovery's own first-parent diff

    def test_base_is_the_merge_base_not_the_branch_tip(self, repo):
        # main moved on after the branch point. Diffing against its tip would
        # show main's own changes as the PR's.
        s = gate_contract.resolve_subject(repo["head"], repo["main_tip"], None)
        assert s.error is None
        assert s.base_sha == repo["root"]
        assert s.diff_base == repo["root"]
        assert s.ignore_from == repo["root"]

    def test_unknown_base_is_an_error(self, repo):
        s = gate_contract.resolve_subject(repo["head"], "0" * 40, None)
        assert s.error == "invalid_base"

    def test_malformed_base_is_an_error_without_calling_git(self, repo):
        real = gate_contract._git_stdout
        calls = []

        async def recording(*args):
            calls.append(args[0])
            return await real(*args)

        with patch.object(gate_contract, "_git_stdout", recording):
            s = gate_contract.resolve_subject(repo["head"], "--output=/tmp/x", None)
        assert s.error == "invalid_base"
        assert "merge-base" not in calls

    def test_unrelated_history_is_an_error(self, repo, tmp_path):
        r = pathlib.Path.cwd()
        _git(r, "checkout", "-q", "--orphan", "island")
        (r / "island.py").write_text("x = 1\n")
        island = _commit(r, "no shared history")
        s = gate_contract.resolve_subject(repo["head"], island, None)
        assert s.error == "invalid_base"

    def test_unresolved_snapshot_is_an_error_not_a_silent_fallback(self, repo):
        # If this returned a subject with no base, the ignore file would be
        # read from the change itself.
        s = gate_contract.resolve_subject("0" * 40, None, None)
        assert s.error == "invalid_snapshot"

    def test_named_paths_leave_the_ignore_source_alone(self, repo):
        # ADR-057 D2: `gate --file-paths` is unchanged. A named path that is
        # omitted already clamps.
        s = gate_contract.resolve_subject(repo["merge"], None, ["app.py"])
        assert s.base_sha is None
        assert s.ignore_from is None

    def test_root_commit_has_no_base(self, repo):
        s = gate_contract.resolve_subject(repo["root"], None, None)
        assert s.error is None
        assert s.base_sha is None
        assert s.ignore_from is None


def _result(**over):
    base = {
        "verification_id": "v1", "verdict": "pass", "confidence": 0.9, "exit_code": 0,
        "unclear_reason": None, "rubric_scores": {}, "blocking_issues": [],
        "rationale": "r", "transcript_location": "/tmp/t",
    }
    base.update(over)
    return base


class TestGateCommand:
    def _run(self, capsys, repo, **kwargs):
        seen = {}

        async def fake_run_verification(request, store):
            seen["subject"] = get_gate_subject()
            seen["called"] = True
            return _result()

        with (
            patch("llm_council.verification.api.run_verification", fake_run_verification),
            patch("llm_council.verification.transcript.create_transcript_store", MagicMock()),
        ):
            code = run_gate(output_format="json", **kwargs)
        return code, json.loads(capsys.readouterr().out), seen

    def test_merge_commit_publishes_the_base_as_ignore_source(self, capsys, repo):
        code, doc, seen = self._run(capsys, repo, snapshot=repo["merge"])
        assert code == 0
        assert seen["subject"].ignore_from == repo["main_tip"]
        assert seen["subject"].diff_base is None
        assert doc["gate"]["ignore_source"] == repo["main_tip"]
        assert doc["gate"]["base_sha"] == repo["main_tip"]
        assert doc["gate"]["head_sha"] == repo["head"]

    def test_base_reaches_the_pipeline_and_the_document(self, capsys, repo):
        code, doc, seen = self._run(
            capsys, repo, snapshot=repo["head"], base=repo["main_tip"]
        )
        assert code == 0
        assert seen["subject"] == GateSubject(diff_base=repo["root"], ignore_from=repo["root"])
        assert doc["gate"]["reviewed_sha"] == repo["head"]
        assert doc["gate"]["base_sha"] == repo["root"]
        assert doc["gate"]["ignore_source"] == repo["root"]

    def test_invalid_snapshot_does_not_run_the_council(self, capsys, repo):
        code, doc, seen = self._run(capsys, repo, snapshot="0" * 40)
        assert code == 2
        assert "called" not in seen
        assert doc["gate"]["outcome_reason"] == "invalid_snapshot"

    def test_the_council_is_given_the_resolved_commit(self, capsys, repo):
        seen = {}

        async def fake(request, store):
            seen["snapshot_id"] = request.snapshot_id
            return _result()

        with (
            patch("llm_council.verification.api.run_verification", fake),
            patch("llm_council.verification.transcript.create_transcript_store", MagicMock()),
        ):
            run_gate(snapshot=repo["merge"][:10], output_format="json")
        capsys.readouterr()
        assert seen["snapshot_id"] == repo["merge"]

    def test_invalid_base_does_not_run_the_council(self, capsys, repo):
        code, doc, seen = self._run(capsys, repo, snapshot=repo["head"], base="0" * 40)
        assert code == 2
        assert "called" not in seen
        assert doc["gate"]["outcome"] == "not_run"
        assert doc["gate"]["outcome_reason"] == "invalid_base"

    def test_the_subject_does_not_leak_out_of_the_run(self, capsys, repo):
        self._run(capsys, repo, snapshot=repo["merge"])
        assert get_gate_subject() is None

    def test_parser_accepts_base(self):
        import argparse

        from llm_council.gate_command import add_gate_parser

        parser = argparse.ArgumentParser()
        add_gate_parser(parser.add_subparsers(dest="command"))
        args = parser.parse_args(["gate", "--snapshot", "abc1234", "--base", "def5678"])
        assert args.base == "def5678"
