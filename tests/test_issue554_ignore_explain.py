"""`llm-council ignore --explain <path> [--sha]` reports layer AND rule (#554).

The last open acceptance criterion of #554. The verdict must come from
`select_blobs` -- the chokepoint verify uses -- so every case here builds a real
temporary repository and, where it matters, checks the two agree.
"""

import ast
import asyncio
import pathlib
import subprocess

import pytest

from llm_council.verification import explain as explain_mod
from llm_council.verification import file_ops
from llm_council.verification.explain import DENIED, OMITTED, REVIEWED, UNDETERMINED, explain_path

FILES = {
    "app.py": "print(1)\n",
    "Makefile": "all:\n\techo hi\n",
    "notes.xyz": "plain text, unlisted extension\n",
    "build/out.txt": "junk\n",
    "gen/api.gen.py": "x = 1\n",
    "gen/keep.gen.py": "x = 2\n",
    "proto/out.pb.py": "x = 3\n",
    "third_party/lib.py": "x = 4\n",
    "logo.svg": "<svg/>\n",
    "node_modules/react/index.js": "x\n",
    ".llmignore": "build/\n*.gen.py\n!keep.gen.py\n",
    ".cursorignore": "app.py\n",
    ".gitattributes": "proto/** linguist-generated\nthird_party/** linguist-vendored\n",
}


def _git(repo, *args):
    return subprocess.run(
        ["git", *args], cwd=repo, capture_output=True, text=True, check=True
    ).stdout.strip()


@pytest.fixture
def repo(tmp_path, monkeypatch):
    root = tmp_path / "r"
    root.mkdir()
    _git(root, "init", "-q", ".")
    _git(root, "config", "user.email", "t@t")
    _git(root, "config", "user.name", "t")
    for name, content in FILES.items():
        f = root / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(content)
    (root / "blob.bin").write_bytes(b"\x00\x01\x02binary\x00")
    _git(root, "add", "-A", "-f")
    _git(root, "commit", "-qm", "init")
    monkeypatch.setattr(file_ops, "_cached_git_root", str(root))
    monkeypatch.chdir(root)
    monkeypatch.setenv("LLM_COUNCIL_FILE_SELECTION", "content")
    monkeypatch.delenv("LLM_COUNCIL_REVIEW_SVG", raising=False)
    return root


def _explain(path, sha=None):
    return asyncio.run(explain_path(path, sha))


class TestEachLayerNamesItsRule:
    def test_secret_boundary(self, repo):
        e = _explain(".env")
        assert (e.outcome, e.layer) == (DENIED, "Q3 secret boundary")
        assert "not overridable" in e.rule

    def test_garbage_names_the_matching_component(self, repo):
        e = _explain("node_modules/react/index.js")
        assert (e.outcome, e.layer) == (OMITTED, "Q2 garbage")
        assert "node_modules" in e.rule

    def test_ignore_file_names_file_and_pattern(self, repo):
        e = _explain("build/out.txt")
        assert (e.outcome, e.layer) == (OMITTED, "Q3b ignore file")
        assert e.rule == ".llmignore: build/"

    def test_ignore_reports_the_pattern_that_matched(self, repo):
        assert _explain("gen/api.gen.py").rule == ".llmignore: *.gen.py"

    def test_negation_re_includes_and_is_reviewed(self, repo):
        e = _explain("gen/keep.gen.py")
        assert e.outcome == REVIEWED

    def test_only_the_highest_precedence_ignore_file_applies(self, repo):
        """.cursorignore lists app.py, but .llmignore is present and wins."""
        assert _explain("app.py").outcome == REVIEWED

    def test_linguist_generated(self, repo):
        e = _explain("proto/out.pb.py")
        assert (e.outcome, e.layer) == (OMITTED, "Q2 reviewability")
        assert "linguist-generated" in e.rule

    def test_linguist_vendored(self, repo):
        assert "linguist-vendored" in _explain("third_party/lib.py").rule

    def test_svg_noise_and_its_override(self, repo, monkeypatch):
        e = _explain("logo.svg")
        assert e.outcome == OMITTED and "LLM_COUNCIL_REVIEW_SVG" in e.rule
        monkeypatch.setenv("LLM_COUNCIL_REVIEW_SVG", "true")
        assert _explain("logo.svg").outcome == REVIEWED

    def test_binary(self, repo):
        e = _explain("blob.bin")
        assert (e.outcome, e.layer) == (OMITTED, "Q1 decodability")
        assert "binary" in e.rule

    def test_too_large(self, repo, monkeypatch):
        monkeypatch.setattr(file_ops, "MAX_BLOB_SIZE_BYTES", 4)
        e = _explain("app.py")
        assert (e.outcome, e.layer) == (OMITTED, "Q1 decodability")
        assert e.rule == "blob is larger than 4 bytes"  # the limit selection applied

    @pytest.mark.parametrize("path", ["app.py", "Makefile", "notes.xyz"])
    def test_reviewed_text_in_content_mode(self, repo, path):
        e = _explain(path)
        assert (e.outcome, e.layer) == (REVIEWED, "Q1 decodability")
        assert e.mode == "content" and e.snapshot


class TestAllowlistMode:
    @pytest.fixture(autouse=True)
    def _allowlist(self, repo, monkeypatch):
        monkeypatch.setenv("LLM_COUNCIL_FILE_SELECTION", "allowlist")

    def test_listed_extension_is_reviewed(self):
        e = _explain("app.py")
        assert (e.outcome, e.layer, e.mode) == (REVIEWED, "Q1 extension allowlist", "allowlist")

    def test_unlisted_extension_is_omitted(self):
        e = _explain("notes.xyz")
        assert (e.outcome, e.layer) == (OMITTED, "Q1 extension allowlist")
        assert "TEXT_EXTENSIONS" in e.rule

    def test_ignore_files_are_not_consulted(self):
        """The ignore family is a content-mode layer; explain must say so by verdict."""
        assert _explain("build/out.txt").outcome == REVIEWED


class TestSnapshot:
    def test_rules_come_from_the_snapshot_not_the_worktree(self, repo):
        (repo / ".llmignore").write_text("app.py\n")  # edited, NOT committed
        assert _explain("app.py").outcome == REVIEWED

    def test_sha_selects_the_snapshot(self, repo):
        first = _git(repo, "rev-parse", "HEAD")
        (repo / ".llmignore").write_text("app.py\n")
        _git(repo, "commit", "-qam", "ignore app.py")
        assert _explain("app.py").outcome == OMITTED
        assert _explain("app.py", first).outcome == REVIEWED
        assert _explain("app.py", first).snapshot == first

    def test_path_not_in_snapshot(self, repo):
        (repo / "new.py").write_text("x\n")  # untracked
        e = _explain("new.py")
        assert e.outcome == UNDETERMINED and "not in this snapshot" in e.rule

    def test_directory_is_not_a_file(self, repo):
        e = _explain("gen")
        assert e.outcome == UNDETERMINED and "tree" in e.rule

    def test_unknown_sha(self, repo):
        e = _explain("app.py", "does-not-exist")
        assert e.outcome == UNDETERMINED and "not a commit" in e.rule

    def test_outside_a_repository(self, tmp_path, monkeypatch):
        monkeypatch.setattr(file_ops, "_cached_git_root", None)
        monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))
        monkeypatch.chdir(tmp_path)
        e = _explain("app.py")
        assert e.outcome == UNDETERMINED and e.snapshot is None

    def test_secret_and_garbage_need_no_repository(self, tmp_path, monkeypatch):
        monkeypatch.setattr(file_ops, "_cached_git_root", None)
        monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))
        monkeypatch.chdir(tmp_path)
        assert _explain("config/.env.production").outcome == DENIED
        assert _explain("__pycache__/x.pyc").outcome == OMITTED


# What select_blobs' own answer must be reported as. Every omission reason it can
# produce for a file that exists in the snapshot is listed, so a new reason
# without an entry fails the agreement test instead of being worded by default.
EXPECTED = {
    None: (REVIEWED, None),
    "denied_secret": (DENIED, "Q3 secret boundary"),
    "garbage": (OMITTED, "Q2 garbage"),
    "ignored": (OMITTED, "Q3b ignore file"),
    "generated": (OMITTED, "Q2 reviewability"),
    "vendored": (OMITTED, "Q2 reviewability"),
    "noise": (OMITTED, "Q2 reviewability"),
    "too_large": (OMITTED, "Q1 decodability"),
    "binary": (OMITTED, "Q1 decodability"),
    "non-text": (OMITTED, "Q1 extension allowlist"),
}


class TestAgreesWithVerify:
    @pytest.mark.parametrize("mode", ["content", "allowlist", "shadow"])
    def test_outcome_and_layer_match_select_blobs_for_every_file(self, repo, monkeypatch, mode):
        """Not just reviewed-or-not: the category and the layer must be select_blobs' own."""
        monkeypatch.setenv("LLM_COUNCIL_FILE_SELECTION", mode)
        (repo / "secrets.yml").write_text("k: v\n")
        (repo / "big.txt").write_text("x" * 200)
        _git(repo, "add", "-A", "-f")
        _git(repo, "commit", "-qm", "more")
        monkeypatch.setattr(file_ops, "MAX_BLOB_SIZE_BYTES", 150)
        sha = _git(repo, "rev-parse", "HEAD")
        paths = _git(repo, "ls-tree", "-r", "--name-only", sha).splitlines()
        selected, omitted = asyncio.run(file_ops.select_blobs(sha, [(p, "explicit") for p in paths]))
        reason = {o.path: o.reason for o in omitted}
        assert {b.path for b in selected} | set(reason) == set(paths)
        seen = set()
        for path in paths:
            e = _explain(path)
            want_outcome, want_layer = EXPECTED[reason.get(path)]
            assert e.outcome == want_outcome, (path, reason.get(path), e)
            if want_layer:
                assert e.layer == want_layer, (path, reason.get(path), e)
            seen.add(reason.get(path))
        if mode == "content":  # the fixture exercises every content-mode reason
            assert seen >= set(EXPECTED) - {"non-text"}

    def test_ignore_rule_is_the_matchers_own_answer(self, repo):
        """The reported pattern is the one pathspec says decided, never a negation."""
        (repo / ".llmignore").write_text("*.py\n!app.py\napp.py\n!gen/\n")
        _git(repo, "commit", "-qam", "layered ignore rules")
        e = _explain("app.py")
        assert (e.outcome, e.rule) == (OMITTED, ".llmignore: app.py")
        assert _explain("third_party/lib.py").rule == ".llmignore: *.py"

    def test_explain_decides_only_through_canonical_code(self):
        """No second copy of the rules: decisions come from file_ops, by name."""
        tree = ast.parse(pathlib.Path(explain_mod.__file__).read_text(encoding="utf-8"))
        called = {
            getattr(n.func, "attr", None) or getattr(n.func, "id", None)
            for n in ast.walk(tree)
            if isinstance(n, ast.Call)
        }
        assert {"select_blobs", "_is_secret_path", "_is_garbage_file", "check_file"} <= called
        # Allowlist/content classification and ignore matching stay inside select_blobs.
        assert not called & {
            "_is_text_file",
            "_classify_decodable",
            "_classify_reviewable",
            "_apply_ignore",
            "match_file",
        }

    def test_garbage_decision_follows_the_canonical_predicate(self, repo, monkeypatch):
        """If file_ops changes what counts as garbage, explain changes with it."""
        monkeypatch.setattr(file_ops, "_is_garbage_file", lambda p: p == "app.py")
        e = _explain("app.py")
        assert (e.outcome, e.layer) == (OMITTED, "Q2 garbage")
        assert _explain("node_modules/react/index.js").layer != "Q2 garbage"


class TestFailureHandling:
    def test_git_failure_after_the_commit_resolves_is_undetermined(self, repo, monkeypatch):
        """Every git call is inside the boundary, not just the first."""
        real = explain_mod._git

        async def flaky(*args):
            if args[0] == "ls-tree":
                raise OSError("git went away")
            return await real(*args)

        monkeypatch.setattr(explain_mod, "_git", flaky)
        e = _explain("app.py")
        assert e.outcome == UNDETERMINED and "OSError" in e.rule

    def test_failure_inside_selection_is_undetermined(self, repo, monkeypatch):
        async def boom(*a, **k):
            raise asyncio.TimeoutError()

        monkeypatch.setattr(file_ops, "select_blobs", boom)
        assert _explain("app.py").outcome == UNDETERMINED

    def test_unreadable_snapshot_is_not_reported_as_a_missing_path(self, repo, monkeypatch):
        real = explain_mod._git

        async def broken_ls_tree(*args):
            if args[0] == "ls-tree":
                return 128, ""
            return await real(*args)

        monkeypatch.setattr(explain_mod, "_git", broken_ls_tree)
        e = _explain("app.py")
        assert e.outcome == UNDETERMINED
        assert "could not read" in e.rule and "not in this snapshot" not in e.rule

    def test_no_decision_from_selection_is_undetermined_not_omitted(self, repo, monkeypatch):
        async def nothing(*a, **k):
            return [], []

        monkeypatch.setattr(file_ops, "select_blobs", nothing)
        e = _explain("app.py")
        assert (e.outcome, e.layer) == (UNDETERMINED, "selection")

    def test_timed_out_git_is_killed_and_reaped(self, repo, monkeypatch):
        """A git call that outlives its timeout must not be left running."""
        import sys

        procs = []

        async def slow_git(*args, **kwargs):
            proc = await asyncio.create_subprocess_exec(
                sys.executable, "-c", "import time; time.sleep(60)", **kwargs
            )
            procs.append(proc)
            return proc

        monkeypatch.setattr(explain_mod, "spawn_git", slow_git)
        monkeypatch.setattr(explain_mod, "ASYNC_SUBPROCESS_TIMEOUT", 0.2)

        async def run():
            e = await explain_path("app.py")
            return e, procs[0].returncode

        e, returncode = asyncio.run(run())
        assert e.outcome == UNDETERMINED and "TimeoutError" in e.rule
        assert returncode is not None, "timed-out git process was left running"

    def test_directory_with_trailing_slash(self, repo):
        e = _explain("gen/")
        assert e.outcome == UNDETERMINED and "tree" in e.rule

    @pytest.mark.parametrize("spelling", ["./app.py", "gen/../app.py", "app.py"])
    def test_path_spellings_are_normalized(self, repo, spelling):
        e = _explain(spelling)
        assert (e.outcome, e.path) == (REVIEWED, "app.py")

    @pytest.mark.parametrize("bad", ["", ".", "..", "../outside.py", "/etc/passwd"])
    def test_paths_outside_the_repository_are_undetermined(self, repo, bad):
        e = _explain(bad)
        assert e.outcome == UNDETERMINED and "inside the repository" in e.rule

    def test_kill_tolerates_a_process_that_already_exited(self, repo, monkeypatch):
        class Gone:
            returncode = None

            async def communicate(self):
                raise asyncio.TimeoutError()

            def kill(self):
                raise ProcessLookupError()

            async def wait(self):
                return 0

        async def spawn(*a, **k):
            return Gone()

        monkeypatch.setattr(explain_mod, "spawn_git", spawn)
        e = _explain("app.py")
        assert e.outcome == UNDETERMINED and "TimeoutError" in e.rule

    def test_control_characters_are_escaped_in_output(self, repo):
        """A repository-supplied name or pattern cannot drive the terminal.

        The name holds an ESC and no glob metacharacter, so whether the ignore
        pattern matches does not depend on bracket-class handling.
        """
        (repo / ".llmignore").write_text("ev\x1bil*\n")
        (repo / "ev\x1bil.txt").write_text("x\n")
        _git(repo, "add", "-A", "-f")
        _git(repo, "commit", "-qm", "odd name")
        e = _explain("ev\x1bil.txt")
        assert (e.outcome, e.layer) == (OMITTED, "Q3b ignore file")
        path_line, _layer, rule_line = e.lines()[:3]
        for line in (path_line, rule_line):
            assert "\x1b" not in line and "\\x1b" in line, line


# What select_blobs' own answer must be reported as. Every omission reason it can
# produce for a file that exists in the snapshot is listed, so a new reason
# without an entry fails the agreement test instead of being worded by default.
EXPECTED = {
    None: (REVIEWED, None),
    "denied_secret": (DENIED, "Q3 secret boundary"),
    "garbage": (OMITTED, "Q2 garbage"),
    "ignored": (OMITTED, "Q3b ignore file"),
    "generated": (OMITTED, "Q2 reviewability"),
    "vendored": (OMITTED, "Q2 reviewability"),
    "noise": (OMITTED, "Q2 reviewability"),
    "too_large": (OMITTED, "Q1 decodability"),
    "binary": (OMITTED, "Q1 decodability"),
    "non-text": (OMITTED, "Q1 extension allowlist"),
}


class TestAgreesWithVerify:
    @pytest.mark.parametrize("mode", ["content", "allowlist", "shadow"])
    def test_outcome_and_layer_match_select_blobs_for_every_file(self, repo, monkeypatch, mode):
        """Not just reviewed-or-not: the category and the layer must be select_blobs' own."""
        monkeypatch.setenv("LLM_COUNCIL_FILE_SELECTION", mode)
        (repo / "secrets.yml").write_text("k: v\n")
        (repo / "big.txt").write_text("x" * 200)
        _git(repo, "add", "-A", "-f")
        _git(repo, "commit", "-qm", "more")
        monkeypatch.setattr(file_ops, "MAX_BLOB_SIZE_BYTES", 150)
        sha = _git(repo, "rev-parse", "HEAD")
        paths = _git(repo, "ls-tree", "-r", "--name-only", sha).splitlines()
        selected, omitted = asyncio.run(file_ops.select_blobs(sha, [(p, "explicit") for p in paths]))
        reason = {o.path: o.reason for o in omitted}
        assert {b.path for b in selected} | set(reason) == set(paths)
        seen = set()
        for path in paths:
            e = _explain(path)
            want_outcome, want_layer = EXPECTED[reason.get(path)]
            assert e.outcome == want_outcome, (path, reason.get(path), e)
            if want_layer:
                assert e.layer == want_layer, (path, reason.get(path), e)
            seen.add(reason.get(path))
        if mode == "content":  # the fixture exercises every content-mode reason
            assert seen >= set(EXPECTED) - {"non-text"}

    def test_ignore_rule_is_the_matchers_own_answer(self, repo):
        """The reported pattern is the one pathspec says decided, never a negation."""
        (repo / ".llmignore").write_text("*.py\n!app.py\napp.py\n!gen/\n")
        _git(repo, "commit", "-qam", "layered ignore rules")
        e = _explain("app.py")
        assert (e.outcome, e.rule) == (OMITTED, ".llmignore: app.py")
        assert _explain("third_party/lib.py").rule == ".llmignore: *.py"

    def test_explain_decides_only_through_canonical_code(self):
        """No second copy of the rules: decisions come from file_ops, by name."""
        tree = ast.parse(pathlib.Path(explain_mod.__file__).read_text(encoding="utf-8"))
        called = {
            getattr(n.func, "attr", None) or getattr(n.func, "id", None)
            for n in ast.walk(tree)
            if isinstance(n, ast.Call)
        }
        assert {"select_blobs", "_is_secret_path", "_is_garbage_file", "check_file"} <= called
        # Allowlist/content classification and ignore matching stay inside select_blobs.
        assert not called & {
            "_is_text_file",
            "_classify_decodable",
            "_classify_reviewable",
            "_apply_ignore",
            "match_file",
        }

    def test_garbage_decision_follows_the_canonical_predicate(self, repo, monkeypatch):
        """If file_ops changes what counts as garbage, explain changes with it."""
        monkeypatch.setattr(file_ops, "_is_garbage_file", lambda p: p == "app.py")
        e = _explain("app.py")
        assert (e.outcome, e.layer) == (OMITTED, "Q2 garbage")
        assert _explain("node_modules/react/index.js").layer != "Q2 garbage"


class TestFailureHandling:
    def test_git_failure_after_the_commit_resolves_is_undetermined(self, repo, monkeypatch):
        """Every git call is inside the boundary, not just the first."""
        real = explain_mod._git

        async def flaky(*args):
            if args[0] == "ls-tree":
                raise OSError("git went away")
            return await real(*args)

        monkeypatch.setattr(explain_mod, "_git", flaky)
        e = _explain("app.py")
        assert e.outcome == UNDETERMINED and "OSError" in e.rule

    def test_failure_inside_selection_is_undetermined(self, repo, monkeypatch):
        async def boom(*a, **k):
            raise asyncio.TimeoutError()

        monkeypatch.setattr(file_ops, "select_blobs", boom)
        assert _explain("app.py").outcome == UNDETERMINED

    def test_unreadable_snapshot_is_not_reported_as_a_missing_path(self, repo, monkeypatch):
        real = explain_mod._git

        async def broken_ls_tree(*args):
            if args[0] == "ls-tree":
                return 128, ""
            return await real(*args)

        monkeypatch.setattr(explain_mod, "_git", broken_ls_tree)
        e = _explain("app.py")
        assert e.outcome == UNDETERMINED
        assert "could not read" in e.rule and "not in this snapshot" not in e.rule

    def test_no_decision_from_selection_is_undetermined_not_omitted(self, repo, monkeypatch):
        async def nothing(*a, **k):
            return [], []

        monkeypatch.setattr(file_ops, "select_blobs", nothing)
        e = _explain("app.py")
        assert (e.outcome, e.layer) == (UNDETERMINED, "selection")

    def test_timed_out_git_is_killed_and_reaped(self, repo, monkeypatch):
        """A git call that outlives its timeout must not be left running."""
        import sys

        procs = []

        async def slow_git(*args, **kwargs):
            proc = await asyncio.create_subprocess_exec(
                sys.executable, "-c", "import time; time.sleep(60)", **kwargs
            )
            procs.append(proc)
            return proc

        monkeypatch.setattr(explain_mod, "spawn_git", slow_git)
        monkeypatch.setattr(explain_mod, "ASYNC_SUBPROCESS_TIMEOUT", 0.2)

        async def run():
            e = await explain_path("app.py")
            return e, procs[0].returncode

        e, returncode = asyncio.run(run())
        assert e.outcome == UNDETERMINED and "TimeoutError" in e.rule
        assert returncode is not None, "timed-out git process was left running"

    def test_directory_with_trailing_slash(self, repo):
        e = _explain("gen/")
        assert e.outcome == UNDETERMINED and "tree" in e.rule

    @pytest.mark.parametrize("spelling", ["./app.py", "gen/../app.py", "app.py"])
    def test_path_spellings_are_normalized(self, repo, spelling):
        e = _explain(spelling)
        assert (e.outcome, e.path) == (REVIEWED, "app.py")

    @pytest.mark.parametrize("bad", ["", ".", "..", "../outside.py", "/etc/passwd"])
    def test_paths_outside_the_repository_are_undetermined(self, repo, bad):
        e = _explain(bad)
        assert e.outcome == UNDETERMINED and "inside the repository" in e.rule

    def test_kill_tolerates_a_process_that_already_exited(self, repo, monkeypatch):
        class Gone:
            returncode = None

            async def communicate(self):
                raise asyncio.TimeoutError()

            def kill(self):
                raise ProcessLookupError()

            async def wait(self):
                return 0

        async def spawn(*a, **k):
            return Gone()

        monkeypatch.setattr(explain_mod, "spawn_git", spawn)
        e = _explain("app.py")
        assert e.outcome == UNDETERMINED and "TimeoutError" in e.rule

    def test_control_characters_are_escaped_in_output(self, repo):
        (repo / ".llmignore").write_text("ev\x1b[2Jil*\n")
        (repo / "ev\x1b[2Jil.txt").write_text("x\n")
        _git(repo, "add", "-A", "-f")
        _git(repo, "commit", "-qm", "odd name")
        text = "\n".join(_explain("ev\x1b[2Jil.txt").lines())
        assert "\x1b" not in text and "\\x1b" in text
        assert "OMITTED" in text


class _Ns:
    def __init__(self, **kw):
        self.__dict__.update(kw)

    def __getattr__(self, name):
        return None


class TestCLI:
    def test_prints_layer_rule_mode_and_snapshot(self, repo, capsys):
        from llm_council.cli import cmd_ignore

        rc = cmd_ignore(_Ns(explain="build/out.txt"))
        out = capsys.readouterr().out
        assert rc == 0
        assert "build/out.txt: OMITTED" in out
        assert "layer: Q3b ignore file" in out and ".llmignore: build/" in out
        assert "mode:  content" in out and "snapshot:" in out

    def test_sha_argument_is_passed_through(self, repo, capsys):
        from llm_council.cli import cmd_ignore

        first = _git(repo, "rev-parse", "HEAD")
        (repo / ".llmignore").write_text("app.py\n")
        _git(repo, "commit", "-qam", "ignore app.py")
        assert cmd_ignore(_Ns(explain="app.py", sha=first)) == 0
        assert "app.py: REVIEWED" in capsys.readouterr().out

    def test_undetermined_exits_2(self, repo, capsys):
        from llm_council.cli import cmd_ignore

        assert cmd_ignore(_Ns(explain="missing.py")) == 2
        assert "UNDETERMINED" in capsys.readouterr().out

    def test_parser_accepts_sha(self, repo, monkeypatch, capsys):
        from llm_council import cli

        monkeypatch.setattr("sys.argv", ["llm-council", "ignore", "--explain", "app.py", "--sha", "HEAD"])
        with pytest.raises(SystemExit) as exit_info:
            cli.main()
        assert exit_info.value.code in (0, None)
        assert "app.py: REVIEWED" in capsys.readouterr().out
