"""#845: `gate.head_sha` must not name a commit that is not the PR's head.

The field was the second parent of any two-parent commit. That is the PR head
for the merge commit GitHub builds for a pull request. It is the BASE branch's
commit when the reviewed snapshot is a PR head that merged the base in, and a
consumer comparing it with the head it asked about then discards a correct
review (observed: two five-minute reviews thrown away).
"""

import pathlib
import subprocess

import pytest

from llm_council.verification import gate_contract, git_queries


def _git(repo: pathlib.Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=repo, capture_output=True, text=True, check=True
    ).stdout.strip()


def _commit(repo, name, message):
    (repo / name).write_text(message + "\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", message)
    return _git(repo, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """main: root -> main_tip. feature: root -> c1 -> head, where `head` is
    "merge main into feature". pr_merge: main_tip + head, as GitHub builds it.
    other: an unrelated branch that feature2 merges."""
    r = tmp_path / "pr"
    r.mkdir()
    _git(r, "init", "-q", "-b", "main", ".")
    _git(r, "config", "user.email", "t@t")
    _git(r, "config", "user.name", "t")
    root = _commit(r, "a.py", "root")
    _git(r, "checkout", "-qb", "feature")
    c1 = _commit(r, "b.py", "feature work")
    _git(r, "checkout", "-q", "main")
    main_tip = _commit(r, "c.py", "main moves on")
    _git(r, "checkout", "-q", "feature")
    _git(r, "merge", "-q", "--no-ff", "-m", "merge main into feature", "main")
    head = _git(r, "rev-parse", "HEAD")
    _git(r, "checkout", "-q", "--detach", main_tip)
    _git(r, "merge", "-q", "--no-ff", "-m", "pr merge", head)
    pr_merge = _git(r, "rev-parse", "HEAD")
    monkeypatch.chdir(r)
    monkeypatch.setattr(git_queries, "_cached_git_root", None)
    return {"root": root, "c1": c1, "main_tip": main_tip, "head": head, "pr_merge": pr_merge}


class TestAHeadThatMergedTheBaseIn:
    def test_the_merged_in_base_commit_is_not_reported_as_the_head(self, repo):
        s = gate_contract.resolve_subject(repo["head"], repo["main_tip"], None)
        assert s.error is None
        assert s.reviewed_sha == repo["head"]
        assert s.head_sha is None  # was main_tip
        # What a consumer compares with the head it asked about:
        assert (s.head_sha or s.reviewed_sha) == repo["head"]

    def test_an_older_base_commit_that_was_merged_in_is_not_the_head_either(self, repo):
        # --base is the base branch's tip NOW; the merge brought in an earlier one.
        newer = _commit_on_main(repo)
        s = gate_contract.resolve_subject(repo["head"], newer, None)
        assert s.head_sha is None

    def test_the_changed_set_and_ignore_source_are_unaffected(self, repo):
        s = gate_contract.resolve_subject(repo["head"], repo["main_tip"], None)
        assert s.base_sha == s.diff_base == s.ignore_from == repo["main_tip"]


class TestAPullRequestMergeCommit:
    def test_with_a_base_the_head_is_still_the_pr_head(self, repo):
        s = gate_contract.resolve_subject(repo["pr_merge"], repo["main_tip"], None)
        assert s.head_sha == repo["head"]

    def test_without_a_base_the_second_parent_is_still_reported(self, repo):
        # Nothing to compare it with, so the documented reading stands.
        assert gate_contract.resolve_subject(repo["pr_merge"], None, None).head_sha == repo["head"]
        assert gate_contract.resolve_subject(repo["head"], None, None).head_sha == repo["main_tip"]


class TestItNeverCostsTheReview:
    def test_a_failed_ancestry_check_keeps_the_second_parent(self, repo, monkeypatch):
        real = gate_contract._git_stdout

        async def flaky(*args):
            if "--is-ancestor" in args:
                raise OSError("git went away")
            return await real(*args)

        monkeypatch.setattr(gate_contract, "_git_stdout", flaky)
        s = gate_contract.resolve_subject(repo["head"], repo["main_tip"], None)
        assert s.error is None and s.head_sha == repo["main_tip"]


def _commit_on_main(repo):
    cwd = pathlib.Path.cwd()
    _git(cwd, "checkout", "-q", "main")
    return _commit(cwd, "d.py", "main moves on again")
