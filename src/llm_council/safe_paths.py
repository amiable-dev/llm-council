"""Writes under `.council/` that do not follow symlinks.

`.council/` lives in the working directory, which is often a checkout of
someone else's commit: a pull request in CI, a branch under review. A commit
can contain symlinks, so a `.council/logs` or `.council/x/decisions.jsonl`
that is a symlink would send this package's own writes somewhere else on the
machine. Every writer of `.council/` goes through this module.

The rule: from the `.council` component of a path downwards, no existing
component may be a symlink, and a file is never opened through one. A path
with no `.council` component (a directory an operator configured, such as
`LLM_COUNCIL_TRANSCRIPT_PATH`) is the operator's choice and its directories
are not checked; a file is still never opened through a symlink.

What this defends against is the content of a checkout, which does not change
while a run is in progress. The directory checks are check-then-use, so they do
not stop another process on the machine from swapping a directory in mid-run.
File opens use `O_NOFOLLOW` where the platform has it, after an explicit check
that works everywhere.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import IO, List, Union

ANCHOR = ".council"
_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)

PathLike = Union[str, Path]


class UnsafePathError(OSError):
    """A path this package was about to write through is a symlink."""


def safe_name(name: str) -> str:
    """`name`, if it is usable as one path component; else `UnsafePathError`.

    For identifiers that become file or directory names. Refuses anything that
    could leave the directory it is joined to.
    """
    bad = (
        not isinstance(name, str)
        or name in ("", ".", "..")
        or any(ch in name for ch in ("/", "\\", "\0"))
        or (os.altsep is not None and os.altsep in name)
    )
    if bad:
        raise UnsafePathError(f"not usable as a file name: {name!r}")
    return name


def _guarded_components(path: Path) -> List[Path]:
    """The prefixes of `path` from its `.council` component down."""
    parts = path.parts
    if ANCHOR not in parts:
        return []
    first = parts.index(ANCHOR)
    return [Path(*parts[: i + 1]) for i in range(first, len(parts))]


def check_not_through_symlink(path: PathLike) -> None:
    """Raise `UnsafePathError` when a guarded component of `path` is a symlink."""
    for prefix in _guarded_components(Path(path)):
        if prefix.is_symlink():
            raise UnsafePathError(f"refusing to write through a symlink: {prefix}")


def safe_mkdir(directory: PathLike) -> None:
    """`mkdir -p`, refusing a symlink at or below `.council`."""
    directory = Path(directory)
    check_not_through_symlink(directory)
    directory.mkdir(parents=True, exist_ok=True)
    check_not_through_symlink(directory)


def _open(path: Path, flags: int) -> int:
    safe_mkdir(path.parent)
    if path.is_symlink():
        raise UnsafePathError(f"refusing to write through a symlink: {path}")
    try:
        return os.open(path, flags | os.O_CREAT | _NOFOLLOW, 0o644)
    except OSError as exc:
        # O_NOFOLLOW on a symlink that appeared after the check above.
        if path.is_symlink():
            raise UnsafePathError(f"refusing to write through a symlink: {path}") from exc
        raise


def safe_open_append(path: PathLike, encoding: str = "utf-8") -> IO[str]:
    """Open `path` for appending and reading (`a+`), never through a symlink."""
    fd = _open(Path(path), os.O_RDWR | os.O_APPEND)
    return os.fdopen(fd, "a+", encoding=encoding)


def safe_append_line(path: PathLike, line: str) -> None:
    """Append `line` and a newline to `path`, never through a symlink."""
    fd = _open(Path(path), os.O_WRONLY | os.O_APPEND)
    with os.fdopen(fd, "a", encoding="utf-8") as handle:
        handle.write(line + "\n")


def safe_write_text(path: PathLike, text: str) -> None:
    """Replace the contents of `path`, never through a symlink."""
    fd = _open(Path(path), os.O_WRONLY | os.O_TRUNC)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(text)
