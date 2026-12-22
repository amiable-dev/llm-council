"""The `gate` command: quality-gate verification for CI/CD (ADR-034, ADR-057).

Lives outside `cli.py` so that file stays under the review cap (#720).
`llm_council.cli` re-exports `run_gate` and `GATE_EXIT_NOTHING_REVIEWED`.
"""

import sys
from typing import List, Optional

#: `gate` exit code when the council never ran because nothing was reviewable
#: (#704). Outside 0/1/2 on purpose: llm-council-action treats any other code
#: as an error, which is the only mapping that cannot read as a result.
GATE_EXIT_NOTHING_REVIEWED = 3  # mirrors gate_contract.EXIT_NOTHING_REVIEWED


def add_gate_parser(subparsers) -> None:
    """Register `gate` and its arguments on the CLI's subparsers."""
    gate_parser = subparsers.add_parser(
        "gate",
        help="Run quality gate verification (for CI/CD)",
    )
    gate_parser.add_argument(
        "--snapshot",
        type=str,
        required=True,
        help="Git commit SHA to verify",
    )
    gate_parser.add_argument(
        "--file-paths",
        type=str,
        nargs="*",
        dest="file_paths",
        help="Specific file paths to verify (space-separated)",
    )
    gate_parser.add_argument(
        "--confidence-threshold",
        type=float,
        default=0.7,
        dest="confidence_threshold",
        help="Minimum confidence to pass (0.0-1.0, default: 0.7)",
    )
    gate_parser.add_argument(
        "--tier",
        choices=["quick", "balanced", "high", "reasoning"],
        default="balanced",
        help="Verification tier: models + timeouts + input cap (default: balanced)",
    )
    gate_parser.add_argument(
        "--rubric-focus",
        type=str,
        dest="rubric_focus",
        help="Focus area: Security, Performance, Testing, General",
    )
    gate_parser.add_argument(
        "--output-format",
        choices=["text", "json"],
        default="text",
        dest="output_format",
        help="Output format (default: text)",
    )
    gate_parser.add_argument(
        "--base",
        type=str,
        default=None,
        help=(
            "Commit the change is measured against (ADR-057). The changed set "
            "becomes merge-base(base, snapshot)..snapshot, and the ignore file "
            "is read from that commit. Use it to review a PR head commit."
        ),
    )


def run_gate(
    snapshot: str,
    file_paths: Optional[List[str]] = None,
    confidence_threshold: float = 0.7,
    rubric_focus: Optional[str] = None,
    output_format: str = "text",
    tier: str = "balanced",
    base: Optional[str] = None,
) -> int:
    """Run quality gate verification for CI/CD.

    Args:
        snapshot: Git commit SHA to verify.
        file_paths: Optional list of specific file paths to verify.
        confidence_threshold: Minimum confidence to pass (0.0-1.0).
        rubric_focus: Optional focus area (Security, Performance, etc.).
        output_format: Output format ('text' or 'json').
        base: Optional commit the change is measured against (ADR-057 D2).

    Returns:
        Exit code: 0=PASS, 1=FAIL, 2=UNCLEAR or the gate did not run,
        3=nothing was reviewable.
    """
    import asyncio
    import json

    # #556: a CI gate must not silently ignore coverage. `warn` (receipt only, no
    # verdict effect) is a foot-gun in a gate — documenting it as unsafe is not a
    # mechanism, so `gate` refuses it outright. Library callers may still use it.
    from llm_council.verification.coverage import gate_rejects_warn
    from llm_council.verification.gate_contract import (
        exit_code_for,
        gate_document,
        resolve_subject,
    )
    from llm_council.verification.gate_subject import GateSubject, set_gate_subject

    # Resolved once, before anything else: every document, including the
    # early-failure ones, reports the same commits.
    subject = resolve_subject(snapshot, base, file_paths)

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
                        subject=subject,
                        message=message,
                    ),
                    indent=2,
                )
            )

    if subject.error:
        # ADR-057 D2: an unusable --snapshot or --base stops the gate. No
        # fallback, which would review something the caller did not ask for
        # or read the ignore file from the change itself.
        if subject.error == "invalid_snapshot":
            message = (
                f"--snapshot {snapshot} does not resolve to a commit in this "
                "repository. The council did not run."
            )
        else:
            message = (
                f"--base {base} is not a commit that shares history with {snapshot}. "
                "The council did not run. In CI, fetch full history "
                "(actions/checkout fetch-depth: 0)."
            )
        _emit_gate_error(subject.error, message)
        print(f"Error: {message}", file=sys.stderr)
        return 2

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
            # The resolved commit, so what is reported and what is reviewed
            # cannot differ (an abbreviated SHA is resolved once).
            snapshot_id=subject.reviewed_sha or snapshot,
            target_paths=file_paths,
            rubric_focus=rubric_focus,
            confidence_threshold=confidence_threshold,
            tier=tier,
        )
        store = create_transcript_store()
        # Published inside this task, so it ends with the run and reaches the
        # pipeline's own tasks by context copy.
        set_gate_subject(
            GateSubject(diff_base=subject.diff_base, ignore_from=subject.ignore_from)
        )
        return await run_verification(request, store)

    try:
        result = asyncio.run(_run())

        # The exit code follows the outcome, not the result's own field: a
        # result that contradicts itself must not exit 0. #704: nothing
        # reviewable exits 3, which llm-council-action maps to an error.
        exit_code = exit_code_for(result)

        if output_format == "json":
            print(
                json.dumps(
                    gate_document(
                        result,
                        snapshot=snapshot,
                        tier=tier,
                        file_paths=file_paths,
                        exit_code=exit_code,
                        subject=subject,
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
