"""The `gate` command: quality-gate verification for CI/CD (ADR-034, ADR-057).

Lives outside `cli.py` so that file stays under the review cap (#720).
`llm_council.cli` re-exports `run_gate` and `GATE_EXIT_NOTHING_REVIEWED`.
"""

import sys
from typing import Optional

#: `gate` exit code when the council never ran because nothing was reviewable
#: (#704). Outside 0/1/2 on purpose: llm-council-action treats any other code
#: as an error, which is the only mapping that cannot read as a result.
GATE_EXIT_NOTHING_REVIEWED = 3


def run_gate(
    snapshot: str,
    file_paths: Optional[list] = None,
    confidence_threshold: float = 0.7,
    rubric_focus: Optional[str] = None,
    output_format: str = "text",
    tier: str = "balanced",
) -> int:
    """Run quality gate verification for CI/CD.

    Args:
        snapshot: Git commit SHA to verify.
        file_paths: Optional list of specific file paths to verify.
        confidence_threshold: Minimum confidence to pass (0.0-1.0).
        rubric_focus: Optional focus area (Security, Performance, etc.).
        output_format: Output format ('text' or 'json').

    Returns:
        Exit code: 0=PASS, 1=FAIL, 2=UNCLEAR
    """
    import asyncio
    import json

    # #556: a CI gate must not silently ignore coverage. `warn` (receipt only, no
    # verdict effect) is a foot-gun in a gate — documenting it as unsafe is not a
    # mechanism, so `gate` refuses it outright. Library callers may still use it.
    from llm_council.verification.coverage import gate_rejects_warn
    from llm_council.verification.gate_contract import gate_document

    def _emit_gate_error(code: str, message: str) -> None:
        # ADR-057 D1: in JSON mode every exit prints one document on stdout.
        # These paths used to print nothing and return the same 2 as a
        # deliberated `unclear`. Text mode is unchanged.
        if output_format == "json":
            print(
                json.dumps(
                    gate_document(
                        None,
                        snapshot=snapshot,
                        tier=tier,
                        file_paths=file_paths,
                        gate_error=code,
                        exit_code=2,
                        message=message,
                    ),
                    indent=2,
                )
            )

    if gate_rejects_warn():
        _emit_gate_error(
            "coverage_policy_refused",
            "LLM_COUNCIL_COVERAGE_POLICY=warn is refused by gate. The council did not run.",
        )
        print(
            "Error: LLM_COUNCIL_COVERAGE_POLICY=warn is unsafe for `gate` — it lets a "
            "pass be returned over files that were never reviewed. Use `clamp` or "
            "`fail`, or acknowledge omissions via LLM_COUNCIL_COVERAGE_ACK_REASONS.",
            file=sys.stderr,
        )
        return 2

    # Check for FastAPI dependency (required for verification module)
    try:
        import fastapi  # noqa: F401
    except ImportError:
        _emit_gate_error(
            "dependency_missing",
            "FastAPI is required for the gate command. The council did not run.",
        )
        print("Error: FastAPI is required for the gate command.", file=sys.stderr)
        print("\nInstall with: pip install 'llm-council-core[http]'", file=sys.stderr)
        return 2  # UNCLEAR

    try:
        from llm_council.verification.api import run_verification, VerifyRequest
        from llm_council.verification.transcript import create_transcript_store
        from llm_council.verification.formatting import format_verification_result
    except ImportError as e:
        _emit_gate_error(
            "dependency_missing",
            "Verification dependencies are not available. The council did not run.",
        )
        print(f"Error: Verification dependencies not available: {e}", file=sys.stderr)
        print("\nInstall with: pip install 'llm-council-core[http]'", file=sys.stderr)
        return 2  # UNCLEAR

    async def _run():
        request = VerifyRequest(
            snapshot_id=snapshot,
            target_paths=file_paths,
            rubric_focus=rubric_focus,
            confidence_threshold=confidence_threshold,
            tier=tier,
        )
        store = create_transcript_store()
        return await run_verification(request, store)

    try:
        result = asyncio.run(_run())

        # #704: a gate that reviewed nothing must not pass. Exit 2 is UNCLEAR,
        # which llm-council-action v1 turns into a PASSING check with a warning
        # unless `fail-on-unclear` is set, so an empty subject gets its own
        # code, which the action maps to an error.
        if result.get("error") == "no_reviewable_content":
            exit_code = GATE_EXIT_NOTHING_REVIEWED
        else:
            exit_code = result.get("exit_code", 2)

        if output_format == "json":
            print(
                json.dumps(
                    gate_document(
                        result,
                        snapshot=snapshot,
                        tier=tier,
                        file_paths=file_paths,
                        exit_code=exit_code,
                    ),
                    indent=2,
                )
            )
        else:
            print(format_verification_result(result))

        return exit_code

    except Exception as e:
        # The exception text stays on stderr, for the operator. The document
        # may be uploaded as an artifact, so it carries the type only.
        _emit_gate_error(
            "gate_exception",
            f"The gate raised {type(e).__name__} before a result was produced. "
            "The council's result is unknown; see the gate's stderr.",
        )
        print(f"Error during verification: {e}", file=sys.stderr)
        return 2  # UNCLEAR
