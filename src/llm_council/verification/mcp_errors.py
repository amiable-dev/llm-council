"""Error results of the MCP `verify` and `audit` tools (#858).

Every error result carries `error_code`, a fixed name from `ERROR_CODES`, so a
caller can tell the cases apart without matching on wording. `error` keeps the
value it always had: for three of the five that is free text, which is why
`error_code` exists.

`internal_error` is the catch-all: the tool raised something it does not
handle. A request that fails validation is `invalid_request` instead. It carries no `unclear_reason`, on purpose. The crash that led here
was deterministic and came after two billed stages, so a caller's rule for
retrying `timeout` or `infra_failure` must not match it.

Pure, and imports nothing from `mcp_server` (test-pinned).
"""

from typing import Any, Dict, Optional

from pydantic import ValidationError

INTERNAL_ERROR = "internal_error"
INVALID_REQUEST = "invalid_request"
INVALID_SNAPSHOT = "invalid_snapshot"
BLOCKING_EVIDENCE_TOO_LARGE = "blocking_evidence_too_large"
SNAPSHOT_RESOLUTION_FAILED = "snapshot_resolution_failed"
VERIFICATION_NOT_FOUND = "verification_not_found"

ERROR_CODES = frozenset(
    {
        INTERNAL_ERROR,
        INVALID_REQUEST,
        INVALID_SNAPSHOT,
        BLOCKING_EVIDENCE_TOO_LARGE,
        SNAPSHOT_RESOLUTION_FAILED,
        VERIFICATION_NOT_FOUND,
    }
)

# What a verify error result says about the verdict: there is none.
_NO_VERDICT: Dict[str, Any] = {"exit_code": 2, "verdict": "unclear", "confidence": 0.0}


def unexpected(exc: BaseException, **extra: Any) -> Dict[str, Any]:
    """The catch-all. `extra` goes after the error fields (audit's id)."""
    return {
        "error": f"Unexpected error: {exc}",
        "error_code": INTERNAL_ERROR,
        "error_type": type(exc).__name__,
        **extra,
    }


def verify_unexpected(exc: BaseException) -> Dict[str, Any]:
    """Whatever `verify` does not catch by type.

    A request that fails validation arrives here too (an unknown tier, a
    malformed snapshot id, a bad evidence item), and that is the caller's
    mistake, not a defect: it gets its own name and the fields at fault. The
    tool keeps one `except Exception`, so the choice is made here.
    """
    result = unexpected(exc)
    if isinstance(exc, ValidationError):
        result["error_code"] = INVALID_REQUEST
        result["invalid_fields"] = sorted(
            {".".join(str(part) for part in err.get("loc", ())) for err in exc.errors()}
        )
    return {**result, **_NO_VERDICT}


def invalid_snapshot(exc: BaseException) -> Dict[str, Any]:
    return {"error": str(exc), "error_code": INVALID_SNAPSHOT, **_NO_VERDICT}


def blocking_evidence_too_large(exc: Any, tier: str) -> Dict[str, Any]:
    """ADR-042: the HTTP 422 body of the verify endpoint, plus `error_code`."""
    return {
        "error": BLOCKING_EVIDENCE_TOO_LARGE,
        "error_code": BLOCKING_EVIDENCE_TOO_LARGE,
        "message": str(exc),
        "evidence_index": exc.index,
        "source": exc.source,
        "chars": exc.chars,
        "budget": exc.budget,
        "tier": tier,
        **_NO_VERDICT,
    }


def snapshot_resolution_failed(exc: Any) -> Dict[str, Any]:
    """#340: the named paths could not be read at the snapshot.

    `repo_root` (#581) is the repository the server searched: on this surface
    a client rooted in one repository can drive work in a sibling.
    """
    return {
        "error": SNAPSHOT_RESOLUTION_FAILED,
        "error_code": SNAPSHOT_RESOLUTION_FAILED,
        "message": str(exc),
        "snapshot_id": exc.snapshot_id,
        "repo_root": getattr(exc, "repo_root", None),
        "unresolved_paths": exc.unresolved_paths,
        "expansion_warnings": exc.expansion_warnings,
        **_NO_VERDICT,
    }


def verification_not_found(exc: BaseException, verification_id: Optional[str]) -> Dict[str, Any]:
    return {
        "error": f"Verification not found: {exc}",
        "error_code": VERIFICATION_NOT_FOUND,
        "verification_id": verification_id,
    }
