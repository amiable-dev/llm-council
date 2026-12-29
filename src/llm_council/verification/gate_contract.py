"""ADR-057 D1: the `gate --output-format json` contract.

`gate` prints the verify result plus one `gate` object. Everything here is a
pure function of fields the result already carries, except `resolve_commit`,
which asks git what the snapshot is.

Deliberately free of FastAPI/Pydantic imports: the document must be printable
when those are missing (`dependency_missing` is one of the outcomes).
"""

import asyncio
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .coverage_summary import counts as file_counts

#: Raised only for a breaking change to a documented field. Separate from the
#: package version: additive fields do not raise it.
GATE_SCHEMA_VERSION = 1

#: `unclear_reason` values that mean the council reviewed and the result does
#: not stand as a pass. Every other non-pass/fail result is `not_run`.
_INCONCLUSIVE_REASONS = frozenset({"low_confidence", "incomplete_coverage"})

_HEX = re.compile(r"^[0-9a-fA-F]{7,40}$")
_FULL_SHA = re.compile(r"^[0-9a-f]{40}$")

#: `gate` exit code when the council never ran because nothing was reviewable
#: (#704). Outside 0/1/2 on purpose.
EXIT_NOTHING_REVIEWED = 3


def exit_code_for(result: Optional[Dict[str, Any]], gate_error: Optional[str] = None) -> int:
    """The process exit code, derived from the outcome.

    Not read from the result's own `exit_code`: a result that says
    `verdict="fail", exit_code=0`, or carries an error marker beside a zero,
    must not exit 0. Only a `pass` outcome exits 0.
    """
    outcome, reason = derive_outcome(result, gate_error)
    if outcome == "pass":
        return 0
    if outcome == "fail":
        return 1
    if reason == "no_reviewable_content":
        return EXIT_NOTHING_REVIEWED
    return 2


def derive_outcome(
    result: Optional[Dict[str, Any]], gate_error: Optional[str] = None
) -> Tuple[str, Optional[str]]:
    """`(outcome, outcome_reason)`. First matching row wins (ADR-057 D1).

    The last row is the fail-closed rule: a verdict or reason this version does
    not know is `not_run`, never "reviewed".
    """
    result = result or {}
    if gate_error:
        return "not_run", gate_error
    marker = result.get("error")
    if marker:
        return "not_run", str(marker)
    verdict = result.get("verdict")
    if verdict == "pass":
        return "pass", None
    if verdict == "fail":
        return "fail", None
    reason = result.get("unclear_reason")
    if verdict == "unclear" and reason in _INCONCLUSIVE_REASONS:
        return "inconclusive", reason
    return "not_run", reason if isinstance(reason, str) else None


def coverage_status(coverage: Optional[Dict[str, Any]]) -> str:
    """`unknown` | `incomplete` | `acknowledged` | `complete`.

    Uses the clamp's own predicate, whatever the verdict: `coverage.clamped`
    exists only when a `pass` was clamped, so it cannot answer for a `fail`.
    """
    if not isinstance(coverage, dict):
        return "unknown"
    from .coverage import clamping_omissions, coverage_ack_reasons

    if clamping_omissions(coverage, coverage_ack_reasons()):
        return "incomplete"
    if coverage.get("omitted"):
        return "acknowledged"
    return "complete"


async def _git_stdout(*args: str) -> Optional[str]:
    """stdout of one git command, or None when it exits non-zero."""
    from .git_exec import spawn_git  # the package's only process launcher

    proc = await spawn_git(
        *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=10)
    except BaseException:
        # Timeout or cancellation: do not leave git running or unreaped.
        try:
            proc.kill()
        except ProcessLookupError:
            pass
        await proc.wait()
        raise
    return stdout.decode("utf-8", "replace") if proc.returncode == 0 else None


async def _rev_list_parents(snapshot: str) -> Optional[str]:
    return await _git_stdout("rev-list", "--parents", "-n", "1", snapshot, "--")


def resolve_commit(snapshot: str) -> Tuple[Optional[str], List[str]]:
    """Full SHA of `snapshot` and its parents, or `(None, [])`.

    Never raises and never guesses: an unresolved commit is reported as null.
    Synchronous: it is called from the `gate` command, outside any event loop.
    Inside a running loop it reports null, like any other failure to resolve.
    """
    if not isinstance(snapshot, str) or not _HEX.match(snapshot):
        return None, []
    try:
        out = asyncio.run(_rev_list_parents(snapshot))
    except Exception:
        return None, []
    parts = (out or "").split()
    if not parts or not all(_FULL_SHA.match(p) for p in parts):
        return None, []
    return parts[0], parts[1:]


def _head_outside_base(head: Optional[str], base: str) -> Optional[str]:
    """`head`, unless the base branch already contains it (#845).

    The second parent of a pull request's merge commit is the PR head, which
    the base does not contain. The second parent of a PR head that merged the
    base branch in is a commit OF the base: reporting it as the head made
    consumers discard a correct review as being for another commit. When the
    check itself cannot run, the second parent is kept.
    """
    if head is None:
        return None
    try:
        # Exit 0 (empty output) means ancestor; anything else comes back None.
        contained = asyncio.run(_git_stdout("merge-base", "--is-ancestor", head, base))
    except Exception:
        return head
    return None if contained is not None else head


@dataclass(frozen=True)
class Subject:
    """What `gate` was asked to review, resolved against git once."""

    reviewed_sha: Optional[str] = None
    base_sha: Optional[str] = None
    head_sha: Optional[str] = None
    #: Passed to discovery. Set only with `--base`; None leaves discovery on
    #: its own first-parent diff.
    diff_base: Optional[str] = None
    #: The commit the ignore file is read from; None means the snapshot.
    ignore_from: Optional[str] = None
    error: Optional[str] = None


def resolve_subject(snapshot: str, base: Optional[str], file_paths: Optional[List[str]]) -> Subject:
    """ADR-057 D2. Never raises; an unusable `--base` is `error="invalid_base"`.

    - a snapshot that does not resolve to a commit is `error="invalid_snapshot"`.
    - `--base`: the changed set and the ignore file both come from
      `merge-base(base, snapshot)`. Not the base's tip: that would show what
      the base branch did meanwhile as the subject's own changes.
    - no `--base`, no named paths: the first parent, which is what discovery
      diffs against (#704). For a PR merge commit that is the base branch.
    - named paths, no `--base`: unchanged. No changed set is computed, and a
      named path that is omitted already clamps.
    """
    reviewed, parents = resolve_commit(snapshot)
    if reviewed is None:
        # Fail closed. Without the commit there is no first parent, and the
        # ignore file would silently fall back to the snapshot's own: the hole
        # D2 closes. A gate that cannot say what it reviewed does not run.
        return Subject(error="invalid_snapshot")
    head = parents[1] if len(parents) == 2 else None
    if base is not None:
        merge_base: Optional[str] = None
        if isinstance(base, str) and _HEX.match(base):
            try:
                out = asyncio.run(_git_stdout("merge-base", base, reviewed))
            except Exception:
                out = None
            candidate = (out or "").strip()
            if _FULL_SHA.match(candidate):
                merge_base = candidate
        if merge_base is None:
            return Subject(reviewed_sha=reviewed, head_sha=head, error="invalid_base")
        head = _head_outside_base(head, base)
        return Subject(
            reviewed_sha=reviewed,
            base_sha=merge_base,
            head_sha=head,
            diff_base=merge_base if file_paths is None else None,
            ignore_from=merge_base,
        )
    first = parents[0] if (parents and file_paths is None) else None
    return Subject(reviewed_sha=reviewed, base_sha=first, head_sha=head, ignore_from=first)


def build_gate_block(
    result: Optional[Dict[str, Any]],
    *,
    snapshot: str,
    tier: Optional[str],
    file_paths: Optional[List[str]],
    gate_error: Optional[str] = None,
    exit_code: Optional[int] = None,
    subject: Optional[Subject] = None,
) -> Dict[str, Any]:
    from llm_council import __version__

    outcome, reason = derive_outcome(result, gate_error)
    if subject is None:
        subject = resolve_subject(snapshot, None, file_paths)
    return {
        "schema_version": GATE_SCHEMA_VERSION,
        "core_version": __version__,
        "outcome": outcome,
        "outcome_reason": reason,
        # The code the PROCESS exits with. The top-level `exit_code` is the
        # verify result's own (0/1/2) and says 2 where `gate` exits 3.
        "exit_code": exit_code,
        "reviewed_sha": subject.reviewed_sha,
        "base_sha": subject.base_sha,
        "head_sha": subject.head_sha,
        # ADR-057 D2: the base when there is one, so a PR cannot write the
        # ignore rules it is reviewed under. Otherwise the reviewed commit.
        "ignore_source": subject.ignore_from or subject.reviewed_sha,
        "tier": tier,
        "coverage_status": coverage_status((result or {}).get("coverage")),
        # #838: how much was read, as numbers. null when there is no receipt.
        "files": file_counts((result or {}).get("coverage")),
    }


def gate_document(
    result: Optional[Dict[str, Any]],
    *,
    snapshot: str,
    tier: Optional[str],
    file_paths: Optional[List[str]],
    gate_error: Optional[str] = None,
    message: Optional[str] = None,
    exit_code: Optional[int] = None,
    subject: Optional[Subject] = None,
) -> Dict[str, Any]:
    """The document `gate` prints in JSON mode.

    With `gate_error`, there is no verify result: the document carries the
    marker and a fixed message.
    """
    if gate_error:
        doc: Dict[str, Any] = {
            "verdict": "unclear",
            "exit_code": 2,
            "error": gate_error,
            "rationale": message or "The gate failed before the council ran.",
        }
    else:
        doc = dict(result or {})
        # A result with neither verdict nor exit code (an error-shaped dict)
        # still has to be a document a consumer can read.
        if doc.get("verdict") not in ("pass", "fail", "unclear"):
            doc["verdict"] = "unclear"
        if not isinstance(doc.get("exit_code"), int):
            doc["exit_code"] = 2
    doc["gate"] = build_gate_block(
        None if gate_error else result,
        snapshot=snapshot,
        tier=tier,
        file_paths=file_paths,
        gate_error=gate_error,
        exit_code=exit_code,
        subject=subject,
    )
    return doc


def load_schema() -> Dict[str, Any]:
    """The JSON Schema that ships in the package."""
    path = Path(__file__).with_name("gate_result.schema.json")
    return json.loads(path.read_text(encoding="utf-8"))
