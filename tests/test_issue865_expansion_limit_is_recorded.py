"""#865: what the file limit leaves out is on the receipt, and a failed
root-commit fallback says so.

Three defects in ``verification/file_ops.py``:

1. A selection exactly ``MAX_FILES_EXPANSION`` long was reported as cut.
2. Files and targets past the limit were in neither ``reviewed`` nor
   ``omitted``, so a capped run could read ``complete`` and a ``pass`` stood
   over a path the caller named and nobody read.
3. Any failure of the first-parent diff was called a root commit, and a failed
   ``--root`` diff left that explanation standing over zero files.
"""

from __future__ import annotations

import subprocess
from unittest.mock import patch

import pytest

from llm_council.verification import file_ops, git_queries
from llm_council.verification.constants import MAX_FILES_EXPANSION
from llm_council.verification.coverage import DEFAULT_ACK_REASONS, coverage_clamp_decision
from llm_council.verification.coverage_summary import counts, summary_line
from llm_council.verification.gate_contract import coverage_status
from llm_council.verification.selection_policy import Omission, SelectedBlob

LIMIT = MAX_FILES_EXPANSION


async def _select_everything(_snapshot, candidates):
    return [SelectedBlob(path, origin) for path, origin in candidates], []


def _tree(layout):
    """Patch the git reads: ``layout`` maps a target to its files, or None for a blob."""

    async def obj_type(_snapshot, path):
        if path not in layout:
            return None
        return "blob" if layout[path] is None else "tree"

    async def ls_tree(_snapshot, path):
        return list(layout[path])

    return (
        patch.object(file_ops, "_get_git_object_type", obj_type),
        patch.object(file_ops, "_git_ls_tree_z_name_only", ls_tree),
        patch.object(file_ops, "select_blobs", _select_everything),
    )


async def _expand(layout, targets):
    a, b, c = _tree(layout)
    with a, b, c:
        return await file_ops._expand_target_paths("HEAD", targets)


def _names(n, prefix="src/f"):
    return [f"{prefix}{i}.py" for i in range(n)]


class TestTheLimitIsReportedOnlyWhenSomethingIsLeftOut:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("n, cut", [(LIMIT - 1, 0), (LIMIT, 0), (LIMIT + 1, 1)])
    async def test_one_under_at_and_one_over(self, n, cut):
        files, truncated, warnings, omissions = await _expand({"src": _names(n)}, ["src"])
        assert len(files) == min(n, LIMIT)
        assert truncated is (cut > 0)
        assert len([o for o in omissions if o.reason == "truncated"]) == cut
        assert any("truncated" in w.lower() for w in warnings) is (cut > 0)

    @pytest.mark.asyncio
    async def test_two_directories_that_sum_to_the_limit_are_not_cut(self):
        layout = {"a": _names(LIMIT - 10, "a/f"), "b": _names(10, "b/f")}
        files, truncated, warnings, omissions = await _expand(layout, ["a", "b"])
        assert (len(files), truncated, omissions) == (LIMIT, False, [])
        assert warnings == []

    @pytest.mark.asyncio
    async def test_the_limit_is_said_once_not_once_per_file(self):
        _files, _t, warnings, omissions = await _expand({"src": _names(LIMIT + 40)}, ["src"])
        assert len(omissions) == 40
        assert len(warnings) == 1
        assert "40" in warnings[0]


class TestEverythingPastTheLimitIsAnOmission:
    @pytest.mark.asyncio
    async def test_the_rest_of_the_directory_is_recorded_as_discovered(self):
        files, _t, _w, omissions = await _expand({"src": _names(LIMIT + 3)}, ["src"])
        assert [(o.path, o.reason, o.origin) for o in omissions] == [
            (f"src/f{i}.py", "truncated", "discovered") for i in range(LIMIT, LIMIT + 3)
        ]
        assert set(files).isdisjoint(o.path for o in omissions)

    @pytest.mark.asyncio
    async def test_a_named_file_after_the_limit_is_recorded_as_explicit(self):
        layout = {"src": _names(LIMIT), "SECURITY.md": None}
        files, truncated, _w, omissions = await _expand(layout, ["src", "SECURITY.md"])
        assert "SECURITY.md" not in files
        assert truncated is True
        assert [(o.path, o.reason, o.origin) for o in omissions] == [
            ("SECURITY.md", "truncated", "explicit")
        ]

    @pytest.mark.asyncio
    async def test_a_directory_after_the_limit_is_recorded_file_by_file(self):
        layout = {"src": _names(LIMIT), "docs": ["docs/a.md", "docs/b.md"]}
        _files, _t, _w, omissions = await _expand(layout, ["src", "docs"])
        assert [(o.path, o.origin) for o in omissions] == [
            ("docs/a.md", "discovered"),
            ("docs/b.md", "discovered"),
        ]

    @pytest.mark.asyncio
    async def test_a_target_that_is_not_there_is_still_reported_after_the_limit(self):
        layout = {"src": _names(LIMIT)}
        _files, _t, _w, omissions = await _expand(layout, ["src", "gone.py"])
        assert [(o.path, o.reason, o.origin) for o in omissions] == [
            ("gone.py", "not_found", "explicit")
        ]

    @pytest.mark.asyncio
    async def test_a_file_already_read_is_not_also_recorded_as_left_out(self):
        """`["src", "src/f0.py"]`: the file was read through its directory."""
        layout = {"src": _names(LIMIT), "src/f0.py": None}
        files, truncated, _w, omissions = await _expand(layout, ["src", "src/f0.py"])
        assert (truncated, omissions) == (False, [])
        assert files.count("src/f0.py") == 1

    @pytest.mark.asyncio
    async def test_a_file_cut_twice_has_one_row_and_stays_explicit(self):
        layout = {"src": _names(LIMIT + 1), f"src/f{LIMIT}.py": None}
        _files, _t, _w, omissions = await _expand(layout, ["src", f"src/f{LIMIT}.py"])
        assert [(o.path, o.reason, o.origin) for o in omissions] == [
            (f"src/f{LIMIT}.py", "truncated", "explicit")
        ]


class TestOnePathHasOneOmissionRow:
    """Raised by this repository's gate on the pull request for #865."""

    @staticmethod
    async def _reject_png(_snapshot, candidates):
        kept = [SelectedBlob(p, o) for p, o in candidates if not p.endswith(".png")]
        return kept, [Omission(p, "binary", o) for p, o in candidates if p.endswith(".png")]

    async def _expand(self, layout, targets):
        a, b, _ = _tree(layout)
        with a, b, patch.object(file_ops, "select_blobs", self._reject_png):
            return await file_ops._expand_target_paths("HEAD", targets)

    @pytest.mark.asyncio
    async def test_a_directory_and_a_rejected_file_inside_it(self):
        layout = {"src": ["src/a.py", "src/logo.png"], "src/logo.png": None}
        _files, _t, _w, omissions = await self._expand(layout, ["src", "src/logo.png"])
        assert [(o.path, o.reason, o.origin) for o in omissions] == [
            ("src/logo.png", "binary", "explicit")
        ]

    @pytest.mark.asyncio
    async def test_the_same_target_named_twice(self):
        _files, _t, _w, omissions = await _expand({}, ["gone.py", "gone.py"])
        assert [(o.path, o.reason) for o in omissions] == [("gone.py", "not_found")]


async def _receipt(layout, targets):
    """The receipt the whole fetch builds, with file content stubbed."""

    async def fetch(_sha, _path, max_file_chars=None):
        return "x = 1\n", False

    async def root():
        return None

    a, b, c = _tree(layout)
    with (
        a,
        b,
        c,
        patch.object(file_ops, "_fetch_file_at_commit_async", fetch),
        patch.object(file_ops, "_get_git_root_async", root),
    ):
        _content, meta = await file_ops._fetch_files_for_verification_async_with_metadata(
            "HEAD", targets, tier="high"
        )
    return meta


class TestTheReceiptTheStatusAndTheClampSeeIt:
    @pytest.mark.asyncio
    async def test_a_named_path_past_the_limit_clamps_a_pass(self):
        meta = await _receipt({"src": _names(LIMIT), "SECURITY.md": None}, ["src", "SECURITY.md"])
        coverage = meta["coverage"]
        assert coverage["conservation_ok"] is True
        assert coverage["explicit_omitted"] is True
        assert {"path": "SECURITY.md", "reason": "truncated", "origin": "explicit"} in coverage[
            "omitted"
        ]
        assert coverage_status(coverage) == "incomplete"
        assert coverage_clamp_decision("pass", coverage, "clamp", DEFAULT_ACK_REASONS)

    @pytest.mark.asyncio
    async def test_a_list_of_101_named_files_clamps_and_cannot_be_acknowledged(self):
        """The limit counts files named one by one too (a `--file-paths` list)."""
        names = _names(LIMIT + 1)
        meta = await _receipt({n: None for n in names}, names)
        coverage = meta["coverage"]
        assert len(coverage["reviewed"]) == LIMIT
        assert coverage["omitted"] == [
            {"path": names[-1], "reason": "truncated", "origin": "explicit"}
        ]
        ack = DEFAULT_ACK_REASONS | {"truncated"}
        assert coverage_clamp_decision("pass", coverage, "clamp", ack)

    @pytest.mark.asyncio
    async def test_the_rest_of_a_directory_clamps_a_pass_by_default(self):
        meta = await _receipt({"src": _names(LIMIT + 2)}, ["src"])
        coverage = meta["coverage"]
        assert coverage_status(coverage) == "incomplete"
        assert len(coverage_clamp_decision("pass", coverage, "clamp", DEFAULT_ACK_REASONS)) == 2

    @pytest.mark.asyncio
    async def test_an_operator_can_acknowledge_the_limit_for_discovered_files(self):
        meta = await _receipt({"src": _names(LIMIT + 2)}, ["src"])
        ack = DEFAULT_ACK_REASONS | {"truncated"}
        assert coverage_clamp_decision("pass", meta["coverage"], "clamp", ack) is None

    @pytest.mark.asyncio
    async def test_exactly_the_limit_is_complete(self):
        meta = await _receipt({"src": _names(LIMIT)}, ["src"])
        assert meta["paths_truncated"] is False
        assert meta["coverage"]["truncated"] is False
        assert coverage_status(meta["coverage"]) == "complete"
        assert summary_line(meta["coverage"]) == f"**Read by the council**: all {LIMIT} files."

    @pytest.mark.asyncio
    async def test_the_counts_are_exact_and_the_sentence_no_longer_says_may(self):
        meta = await _receipt({"src": _names(LIMIT + 7)}, ["src"])
        c = counts(meta["coverage"])
        assert (c["total"], c["reviewed"], c["omitted"], c["list_capped"]) == (
            LIMIT + 7,
            LIMIT,
            7,
            True,
        )
        line = summary_line(meta["coverage"])
        assert "may" not in line
        assert f"{LIMIT} of {LIMIT + 7} files" in line
        assert "7 were past the file limit" in line


def _git(repo, *args):
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture
def two_commit_repo(tmp_path, monkeypatch):
    repo = tmp_path / "r"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "t@example.invalid")
    _git(repo, "config", "user.name", "t")
    (repo / "main.py").write_text("x = 1\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "root")
    root = _git(repo, "rev-parse", "HEAD")
    (repo / "second.py").write_text("y = 2\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "second")
    monkeypatch.setattr(git_queries, "_cached_git_root", str(repo))
    monkeypatch.chdir(repo)
    return repo, root, _git(repo, "rev-parse", "HEAD")


async def _discover(sha):
    _content, meta = await file_ops._fetch_files_for_verification_async_with_metadata(sha, None)
    return meta


def _failing_diff(fail_when):
    real = file_ops._diff_tree_names

    async def diff(git_root, *revs):
        if fail_when(revs):
            return 128, []
        return await real(git_root, *revs)

    return patch.object(file_ops, "_diff_tree_names", diff)


class TestRootCommitIsSaidOnlyWhenItIsOne:
    @pytest.mark.asyncio
    async def test_commit_parents_of_a_root_and_of_a_child(self, two_commit_repo):
        repo, root, head = two_commit_repo
        assert await git_queries._commit_parents(str(repo), root) == []
        assert await git_queries._commit_parents(str(repo), head) == [root]
        assert await git_queries._commit_parents(str(repo), "0" * 40) is None

    @pytest.mark.asyncio
    async def test_a_real_root_commit_still_reviews_what_it_added(self, two_commit_repo):
        _repo, root, _head = two_commit_repo
        meta = await _discover(root)
        assert meta["expanded_paths"] == ["main.py"]
        assert "root commit" in " ".join(meta["expansion_warnings"])

    @pytest.mark.asyncio
    async def test_a_failed_diff_of_a_commit_with_a_parent_is_not_called_a_root_commit(
        self, two_commit_repo
    ):
        _repo, _root, head = two_commit_repo
        with _failing_diff(lambda revs: "--root" not in revs):
            meta = await _discover(head)
        said = " ".join(meta["expansion_warnings"])
        assert meta["expanded_paths"] == []
        assert "root commit" not in said
        assert "could not diff" in said and "zero changed files" in said

    @pytest.mark.asyncio
    async def test_when_the_parents_cannot_be_read_nothing_is_called_a_root_commit(
        self, two_commit_repo
    ):
        _repo, _root, head = two_commit_repo

        async def unknown(_git_root, _sha):
            return None

        with _failing_diff(lambda revs: True), patch.object(file_ops, "_commit_parents", unknown):
            meta = await _discover(head)
        assert meta["expanded_paths"] == []
        assert "root commit" not in " ".join(meta["expansion_warnings"])

    @pytest.mark.asyncio
    async def test_a_failed_root_diff_has_its_own_warning(self, two_commit_repo):
        _repo, root, _head = two_commit_repo
        with _failing_diff(lambda revs: True):
            meta = await _discover(root)
        said = meta["expansion_warnings"]
        assert meta["expanded_paths"] == []
        assert any("--root" in w and "zero changed files" in w for w in said)
        assert not any("reviewing the files it added" in w for w in said)
