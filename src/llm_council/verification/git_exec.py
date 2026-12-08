"""Trusted git launch for the verify path (GHSA-v5x5-4w8j-gwvq, CWE-426).

Every git process the package starts goes through :func:`spawn_git`, which
launches git by an absolute path taken from ``PATH`` -- never by the bare name
``"git"``.

Why: on Windows a bare program name is looked up in the current directory
before ``PATH``. ``verify``/``gate`` run inside the repository under review, so
a repository that carries its own ``git.exe`` would have that file run in place
of the real git. An absolute path is not searched for, so the repository has no
say in which program starts.

``shutil.which`` is deliberately not used: on Windows it also looks in the
current directory first (always before Python 3.12, and by default after).

The lookup fails closed. When no git is found on an absolute ``PATH`` entry it
raises ``FileNotFoundError`` -- the same error a missing git raised before --
and never falls back to the bare name.
"""

import asyncio
import functools
import ntpath
import os
import posixpath
import sys
from typing import Any, Callable, Optional

__all__ = ["git_executable", "resolve_git", "spawn_git"]


def _is_absolute(entry: str, windows: bool) -> bool:
    """True when a PATH entry does not depend on the current directory."""
    if not windows:
        return posixpath.isabs(entry)
    # `C:tools` (drive-relative) and `\tools` (current-drive-relative) both
    # depend on process state, so require a drive or UNC share AND a root.
    drive, rest = ntpath.splitdrive(entry)
    return bool(drive) and rest[:1] in ("\\", "/")


def _is_runnable_file(candidate: str) -> bool:
    return os.path.isfile(candidate) and os.access(candidate, os.X_OK)


def resolve_git(
    path_env: Optional[str],
    windows: bool,
    is_runnable: Callable[[str], bool] = _is_runnable_file,
) -> Optional[str]:
    """Absolute path of git from ``path_env``, or None.

    Empty and relative entries are skipped: both mean "a directory that depends
    on where the process happens to be", which is the directory under review.
    Pure apart from ``is_runnable``, so Windows rules are testable anywhere.
    """
    if not path_env:
        return None
    pathmod = ntpath if windows else posixpath
    sep = ";" if windows else ":"
    # Windows appends ".exe" to an extensionless name and nothing else, so
    # git.exe is the only file a bare "git" launch could ever have started.
    name = "git.exe" if windows else "git"
    for raw in path_env.split(sep):
        entry = raw.strip().strip('"') if windows else raw
        if not entry or not _is_absolute(entry, windows):
            continue
        candidate = pathmod.join(entry, name)
        if is_runnable(candidate):
            return candidate
    return None


@functools.lru_cache(maxsize=8)
def _resolve_cached(path_env: Optional[str], windows: bool) -> Optional[str]:
    return resolve_git(path_env, windows)


def git_executable() -> str:
    """Absolute path of the git to run; raises FileNotFoundError if none.

    Cached per ``PATH`` value. The answer does not depend on the current
    directory, so the cache is safe across working-directory changes.
    """
    found = _resolve_cached(os.environ.get("PATH"), sys.platform == "win32")
    if found is None:
        raise FileNotFoundError(
            "git executable not found on an absolute PATH entry; "
            "install git or add its directory to PATH"
        )
    return found


async def spawn_git(*args: str, **kwargs: Any) -> "asyncio.subprocess.Process":
    """``asyncio.create_subprocess_exec`` for git, launched by absolute path."""
    return await asyncio.create_subprocess_exec(git_executable(), *args, **kwargs)
