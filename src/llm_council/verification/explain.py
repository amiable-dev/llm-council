"""`llm-council ignore --explain`: which layer and rule decides one path (#554).

The verdict is not re-derived here. It comes from :func:`file_ops.select_blobs`,
the same chokepoint `verify` uses, run on the single path -- so this command
cannot drift from what a real run does. This module only adds the *rule* (the
ignore file and pattern, the attribute, the size limit) and the wording.

The display lines are built here, inside ``verification/``, and the CLI prints
them unchanged (the same arrangement as ``file_ops.denylist_summary``).
"""

import asyncio
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple

from . import file_ops
from .constants import ASYNC_SUBPROCESS_TIMEOUT, GARBAGE_FILENAMES, MAX_BLOB_SIZE_BYTES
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
        out = [f"{self.path}: {self.outcome}", f"  layer: {self.layer}", f"  rule:  {self.rule}"]
        where = f"  mode:  {self.mode}"
        if self.snapshot:
            where += f"   snapshot: {self.snapshot[:12]}"
        out.append(where)
        return out


async def _git(*args: str) -> Tuple[int, str]:
    """(returncode, stdout) of one git call from the repository root."""
    proc = await spawn_git(
        *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        cwd=await file_ops._get_git_root_async(),
    )
    stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=ASYNC_SUBPROCESS_TIMEOUT)
    return proc.returncode or 0, stdout.decode("utf-8", errors="replace").strip()


async def _ignore_rule(snapshot: str, path: str) -> str:
    """The ignore file and the last pattern in it that matches ``path``."""
    spec, fname = await file_ops._load_ignore_spec(snapshot)
    if spec is None:
        return "an ignore file in the snapshot"
    winner = None
    for pattern in spec.patterns:  # gitignore semantics: the last match wins
        if pattern.include is not None and pattern.match_file(path) is not None:
            winner = pattern
    shown = getattr(winner, "pattern", None)
    return f"{fname}: {shown}" if shown else f"{fname}"


def _content_rule(reason: str) -> Tuple[str, str]:
    """(layer, rule) for an omission reason produced in content mode."""
    table = {
        "generated": ("Q2 reviewability", "linguist-generated in the snapshot's .gitattributes"),
        "vendored": ("Q2 reviewability", "linguist-vendored in the snapshot's .gitattributes"),
        "noise": ("Q2 reviewability", ".svg is omitted unless LLM_COUNCIL_REVIEW_SVG is set"),
        "too_large": ("Q1 decodability", f"blob is larger than {MAX_BLOB_SIZE_BYTES:,} bytes"),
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

    # Path-only layers first: they hold with or without a repository.
    if file_ops._is_secret_path(path):
        return Explanation(
            path,
            DENIED,
            "Q3 secret boundary",
            "compiled-in secret denylist; not overridable (see --print-defaults)",
            mode,
        )
    garbage = next((part for part in Path(path).parts if part in GARBAGE_FILENAMES), None)
    if garbage is not None:
        return Explanation(path, OMITTED, "Q2 garbage", f"path component {garbage!r}", mode)

    ref = sha or "HEAD"
    try:
        code, snapshot = await _git("rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
    except (OSError, asyncio.TimeoutError) as exc:
        return Explanation(path, UNDETERMINED, "snapshot", f"git could not be run: {exc}", mode)
    if code != 0 or not snapshot:
        return Explanation(
            path,
            UNDETERMINED,
            "snapshot",
            f"{ref!r} is not a commit here (run inside the repository, or pass --sha)",
            mode,
        )

    code, kind = await _git("cat-file", "-t", f"{snapshot}:{path}")
    if code != 0:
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
            layer, rule = "Q1 decodability", "decodable text; no ignore or reviewability rule matched"
        else:
            layer, rule = "Q1 extension allowlist", "extension is in TEXT_EXTENSIONS"
        return Explanation(path, REVIEWED, layer, rule, mode, snapshot)

    reason = omitted[0].reason if omitted else "unknown"
    if reason == "ignored":
        layer, rule = "Q3b ignore file", await _ignore_rule(snapshot, path)
    else:
        layer, rule = _content_rule(reason)
    return Explanation(path, OMITTED, layer, rule, mode, snapshot)
