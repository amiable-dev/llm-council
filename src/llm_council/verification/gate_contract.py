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
from importlib import resources
from typing import Any, Dict, List, Optional, Tuple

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


async def _rev_list_parents(snapshot: str) -> Optional[str]:
    from .git_exec import spawn_git  # the package's only process launcher

    proc = await spawn_git(
        "rev-list", "--parents", "-n", "1", snapshot, "--",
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


def build_gate_block(
    result: Optional[Dict[str, Any]],
    *,
    snapshot: str,
    tier: Optional[str],
    file_paths: Optional[List[str]],
    gate_error: Optional[str] = None,
    exit_code: Optional[int] = None,
) -> Dict[str, Any]:
    from llm_council import __version__

    outcome, reason = derive_outcome(result, gate_error)
    reviewed, parents = resolve_commit(snapshot)
    # A changed set is computed only when no paths were named; it is diffed
    # against the first parent (#704).
    base = parents[0] if (parents and file_paths is None) else None
    head = parents[1] if len(parents) == 2 else None
    return {
        "schema_version": GATE_SCHEMA_VERSION,
        "core_version": __version__,
        "outcome": outcome,
        "outcome_reason": reason,
        # The code the PROCESS exits with. The top-level `exit_code` is the
        # verify result's own (0/1/2) and says 2 where `gate` exits 3.
        "exit_code": exit_code,
        "reviewed_sha": reviewed,
        "base_sha": base,
        "head_sha": head,
        # The ignore file is read from the reviewed commit today. ADR-057 D2
        # moves this to the base.
        "ignore_source": reviewed,
        "tier": tier,
        "coverage_status": coverage_status((result or {}).get("coverage")),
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
    )
    return doc


def load_schema() -> Dict[str, Any]:
    """The JSON Schema that ships in the package."""
    text = (
        resources.files("llm_council.verification")
        .joinpath("gate_result.schema.json")
        .read_text(encoding="utf-8")
    )
    return json.loads(text)
