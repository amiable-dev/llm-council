"""`llm-council ignore --explain`: which layer and rule decides one path (#554).

No selection rule is re-implemented here. For a file in the snapshot the verdict
comes from :func:`file_ops.select_blobs`, the same chokepoint `verify` uses, run
on the single path. The two path-only layers (secret, garbage) are answered
first by the canonical predicates ``select_blobs`` itself calls, so they can be
explained without a repository. This module only adds the *rule* (the ignore
file and pattern, the attribute, the size limit) and the wording.

The display lines are built here, inside ``verification/``, and the CLI prints
them unchanged (the same arrangement as ``file_ops.denylist_summary``).
"""

import asyncio
import posixpath
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple

from . import blob_selection, file_ops, selection_policy
from .constants import ASYNC_SUBPROCESS_TIMEOUT, GARBAGE_FILENAMES
from .git_exec import spawn_git

__all__ = ["Explanation", "explain_path"]

REVIEWED = "REVIEWED"
OMITTED = "OMITTED"
DENIED = "DENIED"
UNDETERMINED = "UNDETERMINED"


@dataclass(frozen=True)
class Explanation:
    """One path's selection outcome, with the layer and rule that produced it."""

    path: str
    outcome: str
    layer: str
    rule: str
    mode: str
    snapshot: Optional[str] = None

    @property
    def decided(self) -> bool:
        return self.outcome != UNDETERMINED

    def lines(self) -> List[str]:
        # Paths and ignore patterns come from the repository: escape control
        # characters so they cannot forge lines or drive the terminal.
        out = [
            f"{_printable(self.path)}: {self.outcome}",
            f"  layer: {self.layer}",
            f"  rule:  {_printable(self.rule)}",
        ]
        where = f"  mode:  {self.mode}"
        if self.snapshot:
            where += f"   snapshot: {self.snapshot[:12]}"
        out.append(where)
        return out


def _printable(text: str) -> str:
    """``text`` with control characters shown as escapes (display only)."""
    if text.isprintable():
        return text
    return "".join(ch if ch.isprintable() else ch.encode("unicode_escape").decode() for ch in text)


async def _git(*args: str) -> Tuple[int, str]:
    """(returncode, stdout) of one git call from the repository root.

    A call that times out is killed and reaped before the timeout propagates,
    so an explanation never leaves a git process behind.
    """
    proc = await spawn_git(
        *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        cwd=await file_ops._get_git_root_async(),
    )
    try:
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=ASYNC_SUBPROCESS_TIMEOUT)
    except BaseException:  # timeout or cancellation: do not orphan the process
        try:
            proc.kill()
        except ProcessLookupError:
            pass  # it exited between the timeout and the kill
        await file_ops._wait_killed_process(proc)
        raise
    return proc.returncode or 0, stdout.decode("utf-8", errors="replace")


async def _snapshot_entry_type(snapshot: str, path: str) -> Tuple[bool, Optional[str]]:
    """(git succeeded, object type of ``path`` in ``snapshot`` or None if absent).

    ``ls-tree`` exits 0 with no output for a path that is not in the snapshot
    and non-zero only when git itself failed, so a missing path and a broken
    repository are told apart without reading git's error text.
    """
    code, out = await _git("ls-tree", "-z", "--full-tree", snapshot, "--", path)
    if code != 0:
        return False, None
    entries = [e for e in out.split("\0") if e]
    for entry in entries:
        meta, _, name = entry.partition("\t")
        if name == path:
            return True, meta.split()[1]
    return True, None


async def _ignore_rule(snapshot: str, path: str) -> str:
    """The ignore file and the pattern that decided ``path``.

    The deciding pattern is the one the matcher itself reports (``check_file``),
    the same object and precedence ``select_blobs`` used to omit the path.
    """
    spec, fname = await file_ops._load_ignore_spec(snapshot)
    if spec is None:
        return "an ignore file in the snapshot"
    index = spec.check_file(path).index
    shown = getattr(spec.patterns[index], "pattern", None) if index is not None else None
    return f"{fname}: {shown}" if shown else f"{fname}"


def _content_rule(reason: str) -> Tuple[str, str]:
    """(layer, rule) for an omission reason produced in content mode."""
    table = {
        "generated": ("Q2 reviewability", "linguist-generated in the snapshot's .gitattributes"),
        "vendored": ("Q2 reviewability", "linguist-vendored in the snapshot's .gitattributes"),
        "noise": ("Q2 reviewability", ".svg is omitted unless LLM_COUNCIL_REVIEW_SVG is set"),
        # Read at call time from blob_selection: the limit selection actually applied.
        "too_large": (
            "Q1 decodability",
            f"blob is larger than {blob_selection.MAX_BLOB_SIZE_BYTES:,} bytes",
        ),
        "binary": (
            "Q1 decodability",
            "git treats the blob as binary (NUL byte, or -diff/binary in .gitattributes)",
        ),
        "non-text": ("Q1 extension allowlist", "extension is not in TEXT_EXTENSIONS"),
    }
    return table.get(reason, ("selection", reason))


async def explain_path(path: str, sha: Optional[str] = None) -> Explanation:
    """Explain how ``verify`` would treat ``path`` (repository-root relative).

    ``sha`` defaults to ``HEAD``. The secret and garbage layers need no
    repository; every other layer reads the snapshot, as ``verify`` does.
    """
    mode = file_ops.file_selection_mode()

    # git names blobs by their normalized repository-relative path, so compare
    # like with like: `./app.py` and `gen/` become `app.py` and `gen`.
    shown = path
    path = posixpath.normpath(path.replace("\\", "/")) if path else path
    if not path or path == "." or path.startswith(("/", "../")) or path == "..":
        return Explanation(
            shown,
            UNDETERMINED,
            "snapshot",
            "not a path inside the repository (give it relative to the repository root)",
            mode,
        )

    # Path-only layers first: they hold with or without a repository. The
    # DECISION is the canonical predicate's (the ones select_blobs calls); only
    # the wording of the rule is produced here.
    if selection_policy._is_secret_path(path):
        return Explanation(
            path,
            DENIED,
            "Q3 secret boundary",
            "compiled-in secret denylist; not overridable (see --print-defaults)",
            mode,
        )
    if selection_policy._is_garbage_file(path):
        component = next((part for part in Path(path).parts if part in GARBAGE_FILENAMES), None)
        rule = f"path component {component!r}" if component else "deny-listed generated/noise path"
        return Explanation(path, OMITTED, "Q2 garbage", rule, mode)

    try:
        return await _explain_in_snapshot(path, sha or "HEAD", mode)
    except (OSError, asyncio.TimeoutError) as exc:
        # git missing, unreadable repository, or a call that timed out: say so
        # instead of raising or guessing a verdict.
        return Explanation(
            path, UNDETERMINED, "snapshot", f"git could not be run: {type(exc).__name__}", mode
        )


async def _explain_in_snapshot(path: str, ref: str, mode: str) -> Explanation:
    """The snapshot-dependent layers. Raises OSError/TimeoutError on git failure."""
    code, out = await _git("rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
    snapshot = out.strip()
    if code != 0 or not snapshot:
        return Explanation(
            path,
            UNDETERMINED,
            "snapshot",
            f"{ref!r} is not a commit here (run inside the repository, or pass --sha)",
            mode,
        )

    readable, kind = await _snapshot_entry_type(snapshot, path)
    if not readable:
        return Explanation(
            path, UNDETERMINED, "snapshot", "git could not read this snapshot", mode, snapshot
        )
    if kind is None:
        return Explanation(
            path,
            UNDETERMINED,
            "snapshot",
            "path is not in this snapshot (paths are relative to the repository root; "
            "uncommitted files are never read)",
            mode,
            snapshot,
        )
    if kind != "blob":
        return Explanation(
            path, UNDETERMINED, "snapshot", f"path is a {kind}, not a file", mode, snapshot
        )

    selected, omitted = await file_ops.select_blobs(snapshot, [(path, "explicit")])
    if selected:
        if mode == "content":
            layer, rule = (
                "Q1 decodability",
                "decodable text; no ignore or reviewability rule matched",
            )
        else:
            layer, rule = "Q1 extension allowlist", "extension is in TEXT_EXTENSIONS"
        return Explanation(path, REVIEWED, layer, rule, mode, snapshot)
    if not omitted:
        # select_blobs accounts for every candidate; if it ever does not, do not
        # invent a verdict.
        return Explanation(
            path, UNDETERMINED, "selection", "selection returned no decision", mode, snapshot
        )

    reason = omitted[0].reason
    if reason == "ignored":
        layer, rule = "Q3b ignore file", await _ignore_rule(snapshot, path)
    else:
        layer, rule = _content_rule(reason)
    return Explanation(path, OMITTED, layer, rule, mode, snapshot)
