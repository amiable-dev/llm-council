"""GHSA-v5x5-4w8j-gwvq: git is launched by absolute path, never by bare name.

On Windows a bare program name is looked up in the current directory before
PATH, so a reviewed repository carrying its own ``git.exe`` would have it run.
These tests simulate the Windows rules through the pure resolver (no Windows
runner needed) and pin the architecture so a bare launch cannot come back.
"""

import ast
import asyncio
import os
import pathlib
import sys
from unittest.mock import AsyncMock, patch

import pytest

from llm_council.verification import file_ops, git_exec
from llm_council.verification.git_exec import git_executable, resolve_git, spawn_git
from llm_council.verification import git_queries  # patch where read (#720)

PKG = pathlib.Path(git_exec.__file__).parent.parent
REAL_WIN_GIT = "C:\\Program Files\\Git\\cmd\\git.exe"
WIN_PATH = "C:\\Windows\\system32;C:\\Program Files\\Git\\cmd"


def _exists(*present):
    return lambda candidate: candidate in present


class TestWindowsResolution:
    def test_planted_git_in_working_directory_is_never_chosen(self):
        """The reported attack: git.exe sits in the directory under review."""
        planted = {"git.exe", ".\\git.exe", "C:\\repo\\git.exe"}
        seen = []

        def is_runnable(candidate):
            seen.append(candidate)
            return candidate in planted or candidate == REAL_WIN_GIT

        assert resolve_git(WIN_PATH, True, is_runnable) == REAL_WIN_GIT
        assert not planted & set(seen), "the working directory was probed"

    @pytest.mark.parametrize(
        "entry",
        ["", ".", ".\\", "tools", "..\\bin", "C:tools", "\\tools", "/tools", '"."', " . "],
    )
    def test_relative_and_empty_path_entries_are_skipped(self, entry):
        """Each of these resolves against the current directory or drive."""
        anything = lambda candidate: True  # noqa: E731
        assert resolve_git(entry, True, anything) is None
        assert resolve_git(f"{entry};C:\\Program Files\\Git\\cmd", True, anything) == REAL_WIN_GIT

    def test_first_absolute_entry_with_git_wins(self):
        path = "C:\\a;D:\\b;C:\\c"
        assert resolve_git(path, True, _exists("D:\\b\\git.exe", "C:\\c\\git.exe")) == "D:\\b\\git.exe"

    def test_unc_and_quoted_entries_are_accepted(self):
        assert resolve_git("\\\\srv\\share\\bin", True, lambda c: True) == "\\\\srv\\share\\bin\\git.exe"
        assert resolve_git('"C:\\Program Files\\Git\\cmd"', True, lambda c: True) == REAL_WIN_GIT

    def test_only_git_exe_is_considered(self):
        """A bare "git" launch could only ever start git.exe; keep it that way."""
        scripts = _exists("C:\\x\\git.bat", "C:\\x\\git.cmd", "C:\\x\\git", "C:\\x\\git.com")
        assert resolve_git("C:\\x", True, scripts) is None

    @pytest.mark.parametrize("path_env", [None, "", ";;", "."])
    def test_no_usable_path_resolves_to_nothing(self, path_env):
        assert resolve_git(path_env, True, lambda c: True) is None


class TestPosixResolution:
    def test_relative_and_empty_entries_are_skipped(self):
        anything = lambda candidate: True  # noqa: E731
        assert resolve_git(".::bin:/usr/bin", False, anything) == "/usr/bin/git"
        assert resolve_git(".::bin", False, anything) is None

    def test_absolute_entries_searched_in_order(self):
        assert resolve_git("/a:/b", False, _exists("/b/git")) == "/b/git"


class TestGitExecutable:
    def test_returns_an_absolute_existing_file(self):
        found = git_executable()
        assert os.path.isabs(found) and os.path.isfile(found)

    def test_fails_closed_when_git_is_not_on_path(self, monkeypatch):
        """No fallback to the bare name -- that fallback IS the vulnerability."""
        monkeypatch.setenv("PATH", ".")
        with pytest.raises(FileNotFoundError):
            git_executable()

    def test_fails_closed_when_path_is_unset(self, monkeypatch):
        monkeypatch.delenv("PATH", raising=False)
        with pytest.raises(FileNotFoundError):
            git_executable()

    @pytest.mark.skipif(sys.platform == "win32", reason="builds a POSIX fake git")
    def test_git_in_working_directory_is_ignored_with_dot_on_path(self, tmp_path, monkeypatch):
        """End to end on this platform: a planted git in cwd, `.` first on PATH."""
        planted = tmp_path / "git"
        planted.write_text("#!/bin/sh\nexit 0\n")
        planted.chmod(0o755)
        real = git_executable()
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("PATH", os.pathsep.join([".", "", os.path.dirname(real)]))
        assert git_executable() == real

    def test_spawn_git_passes_the_absolute_path_as_argv0(self):
        with patch("asyncio.create_subprocess_exec", AsyncMock()) as mock_exec:
            asyncio.run(spawn_git("rev-parse", "--show-toplevel", cwd="/x"))
        args, kwargs = mock_exec.call_args
        assert args == (git_executable(), "rev-parse", "--show-toplevel")
        assert kwargs == {"cwd": "/x"}

    def test_spawn_git_does_not_launch_anything_when_git_is_missing(self, monkeypatch):
        monkeypatch.setenv("PATH", ".")
        with patch("asyncio.create_subprocess_exec", AsyncMock()) as mock_exec:
            with pytest.raises(FileNotFoundError):
                asyncio.run(spawn_git("status"))
        mock_exec.assert_not_called()


@pytest.mark.skipif(sys.platform != "win32", reason="needs the real Windows program lookup")
class TestOnRealWindows:
    """Runs in the `Windows git launch` CI job: the report's setup, for real.

    A harmless system program is copied to ``git.exe`` in the working
    directory. If it runs instead of git, the output is not ``git version``.
    """

    @staticmethod
    def _plant(tmp_path, monkeypatch):
        import shutil as _shutil  # test-only: copying a file, not finding git

        system_root = os.environ.get("SystemRoot", "C:\\Windows")
        _shutil.copy(os.path.join(system_root, "System32", "whoami.exe"), tmp_path / "git.exe")
        monkeypatch.chdir(tmp_path)

    @staticmethod
    def _output(launch):
        async def go():
            proc = await launch()
            out, _ = await proc.communicate()
            return out.decode(errors="replace")

        return asyncio.run(go())

    def test_planted_git_exe_is_not_run(self, tmp_path, monkeypatch):
        self._plant(tmp_path, monkeypatch)
        pipe = asyncio.subprocess.PIPE
        out = self._output(lambda: spawn_git("--version", stdout=pipe, stderr=pipe))
        assert out.startswith("git version"), out
        assert not os.path.samefile(os.path.dirname(git_executable()), tmp_path)

    def test_control_bare_name_does_run_the_planted_file(self, tmp_path, monkeypatch):
        """Proves the test above bites: this is the launch the package used to make."""
        self._plant(tmp_path, monkeypatch)
        pipe = asyncio.subprocess.PIPE
        out = self._output(
            lambda: asyncio.create_subprocess_exec("git", "--version", stdout=pipe, stderr=pipe)
        )
        assert not out.startswith("git version"), out


class TestFirstVerifyCallUsesTrustedGit:
    def test_git_root_lookup_launches_the_resolved_git(self, monkeypatch):
        """The call the report triggered first: `git rev-parse --show-toplevel`."""
        monkeypatch.setattr(git_queries, "_cached_git_root", None)  # restored afterwards
        proc = AsyncMock()
        proc.communicate.return_value = (b"/repo\n", b"")
        proc.returncode = 0
        with patch("asyncio.create_subprocess_exec", AsyncMock(return_value=proc)) as mock_exec:
            asyncio.run(file_ops._get_git_root_async())
        argv = mock_exec.call_args.args
        assert argv[0] == git_executable()
        assert argv[1:3] == ("rev-parse", "--show-toplevel")


_LAUNCHERS = {
    "asyncio": {"create_subprocess_exec", "create_subprocess_shell"},
    "subprocess": {
        "Popen",
        "run",
        "call",
        "check_call",
        "check_output",
        "getoutput",
        "getstatusoutput",
    },
    "os": {"system", "popen", "startfile"},
}


def _process_launches(tree):
    """(lineno, description) for every call that can start a program."""
    hits = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Attribute):
            owner = getattr(func.value, "id", None)
            is_os_exec = owner == "os" and func.attr.startswith(("exec", "spawn", "posix_spawn"))
            if func.attr in _LAUNCHERS.get(owner, ()) or is_os_exec:
                hits.append((node.lineno, f"{owner}.{func.attr}"))
        elif isinstance(func, ast.Name) and func.id in {
            "create_subprocess_exec",
            "create_subprocess_shell",
            "Popen",
        }:
            hits.append((node.lineno, func.id))
    return hits


class TestArchitectureSingleLauncher:
    def test_git_exec_is_the_only_module_that_starts_a_process(self):
        """A new launch elsewhere must be routed through git_exec (or reviewed)."""
        offenders = []
        for py in sorted(PKG.rglob("*.py")):
            if py.name == "git_exec.py":
                continue
            tree = ast.parse(py.read_text(encoding="utf-8"), filename=str(py))
            offenders += [f"{py.relative_to(PKG)}:{ln} {what}" for ln, what in _process_launches(tree)]
        assert not offenders, f"process launched outside verification/git_exec.py: {offenders}"

    def test_git_exec_launches_only_through_the_resolved_path(self):
        tree = ast.parse(pathlib.Path(git_exec.__file__).read_text(encoding="utf-8"))
        launches = [
            n
            for n in ast.walk(tree)
            if isinstance(n, ast.Call) and getattr(n.func, "attr", None) == "create_subprocess_exec"
        ]
        assert len(launches) == 1
        first = launches[0].args[0]
        assert isinstance(first, ast.Call) and getattr(first.func, "id", None) == "git_executable"

    def test_no_bare_git_program_name_in_the_package(self):
        """No string literal "git" used as a call argument or list head in src/."""
        offenders = []
        for py in sorted(PKG.rglob("*.py")):
            tree = ast.parse(py.read_text(encoding="utf-8"), filename=str(py))
            for node in ast.walk(tree):
                first = None
                if isinstance(node, ast.Call) and node.args:
                    first = node.args[0]
                elif isinstance(node, ast.List) and node.elts and isinstance(node.ctx, ast.Load):
                    first = node.elts[0]
                if isinstance(first, ast.Constant) and first.value in ("git", "git.exe"):
                    offenders.append(f"{py.relative_to(PKG)}:{node.lineno}")
        assert not offenders, f'bare "git" program name: {offenders}'

    def test_shutil_which_is_not_used_to_find_git(self):
        """shutil.which looks in the current directory first on Windows."""
        source = pathlib.Path(git_exec.__file__).read_text(encoding="utf-8")
        tree = ast.parse(source)
        imported = {
            alias.name for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom)) for alias in n.names
        } | {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        assert "shutil" not in imported and "which" not in imported
