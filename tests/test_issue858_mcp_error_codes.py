"""#858: every error result of the MCP `verify` and `audit` tools has a name.

The catch-all used to return only free text ("Unexpected error: ..."), so a
caller could not tell a crash from any other unclear result without matching
on wording. `error_code` is a fixed name on every error result.

`error` keeps the value it had (removing or renaming it would break a caller
that reads it), so each test pins the old fields as well as the new one.
"""

import ast
import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from llm_council.verification import mcp_errors
from llm_council.verification.api import BlockingEvidenceTooLarge, SnapshotResolutionError
from llm_council.verification.context import InvalidSnapshotError
from llm_council.verification.transcript import TranscriptNotFoundError

SRC = Path(__file__).parent.parent / "src" / "llm_council"


async def _verify_raising(exc: BaseException) -> dict:
    from llm_council.mcp_server import verify

    with (
        patch("llm_council.mcp_server.run_verification", side_effect=exc),
        patch("llm_council.mcp_server.create_transcript_store", return_value=MagicMock()),
    ):
        return json.loads(await verify(snapshot_id="abc1234", tier="high"))


async def _audit_raising(exc: BaseException) -> dict:
    from llm_council.mcp_server import audit

    store = MagicMock()
    store.read_all_stages.side_effect = exc
    with patch("llm_council.mcp_server.create_transcript_store", return_value=store):
        return json.loads(await audit(verification_id="ver_abc123"))


class TestVerifyCatchAll:
    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "exc",
        [
            TypeError("'>' not supported between instances of 'NoneType' and 'float'"),
            RuntimeError("boom"),
            KeyError("stage3"),
        ],
    )
    async def test_any_unexpected_exception_has_the_same_name(self, exc):
        result = await _verify_raising(exc)
        assert result["error_code"] == "internal_error"
        assert result["error_type"] == type(exc).__name__

    @pytest.mark.asyncio
    async def test_the_fields_it_already_had_are_unchanged(self):
        result = await _verify_raising(RuntimeError("boom"))
        assert result["error"] == "Unexpected error: boom"
        assert result["exit_code"] == 2
        assert result["verdict"] == "unclear"
        assert result["confidence"] == 0.0

    @pytest.mark.asyncio
    async def test_it_is_not_named_like_something_worth_retrying(self):
        """The #858 crash was deterministic and came after two billed stages."""
        result = await _verify_raising(RuntimeError("boom"))
        assert "unclear_reason" not in result
        assert result["error_code"] not in {"timeout", "infra_failure"}


class TestCallerMistakes:
    """Through the real tool, unpatched up to the pipeline: nothing is spent.

    These used to fall into the catch-all, which would have named a caller's
    mistake a defect of the tool.
    """

    @staticmethod
    async def _verify(**kwargs) -> dict:
        from llm_council.mcp_server import verify

        reached = AssertionError("the pipeline was reached")
        with patch("llm_council.verification.api._run_verification_pipeline", side_effect=reached):
            return json.loads(await verify(**kwargs))

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "kwargs, field",
        [
            ({"snapshot_id": "abc1234", "tier": "nope"}, "tier"),
            ({"snapshot_id": "not a sha!"}, "snapshot_id"),
            ({"snapshot_id": "abc1234", "confidence_threshold": 7}, "confidence_threshold"),
            ({"snapshot_id": "abc1234", "evidence": ["x"]}, "evidence.0"),
            (
                {
                    "snapshot_id": "abc1234",
                    "evidence": [{"source": "has space", "content": "x", "strength": "blocking"}],
                },
                "evidence.0.source",
            ),
        ],
    )
    async def test_a_request_that_fails_validation_is_named_invalid_request(self, kwargs, field):
        result = await self._verify(**kwargs)
        assert result["error_code"] == "invalid_request"
        assert result["error_type"] == "ValidationError"
        assert field in result["invalid_fields"]
        # Unchanged from before: the old text and the verdict fields.
        assert result["error"].startswith("Unexpected error: ")
        assert "validation error" in result["error"]
        assert (result["exit_code"], result["verdict"], result["confidence"]) == (2, "unclear", 0.0)


class TestVerifyNamedErrors:
    @pytest.mark.asyncio
    async def test_invalid_snapshot(self):
        result = await _verify_raising(InvalidSnapshotError("Invalid snapshot ID: zz"))
        assert result["error_code"] == "invalid_snapshot"
        assert result["error"] == "Invalid snapshot ID: zz"
        assert (result["exit_code"], result["verdict"], result["confidence"]) == (2, "unclear", 0.0)

    @pytest.mark.asyncio
    async def test_blocking_evidence_too_large(self):
        exc = BlockingEvidenceTooLarge(index=0, source="blk@1", chars=10000, budget=4000)
        result = await _verify_raising(exc)
        assert result["error_code"] == result["error"] == "blocking_evidence_too_large"
        assert result == {
            "error": "blocking_evidence_too_large",
            "error_code": "blocking_evidence_too_large",
            "message": str(exc),
            "evidence_index": 0,
            "source": "blk@1",
            "chars": 10000,
            "budget": 4000,
            "tier": "high",
            "exit_code": 2,
            "verdict": "unclear",
            "confidence": 0.0,
        }

    @pytest.mark.asyncio
    async def test_snapshot_resolution_failed(self):
        exc = SnapshotResolutionError(
            snapshot_id="abc1234", unresolved_paths=["a.py"], expansion_warnings=["w"]
        )
        result = await _verify_raising(exc)
        assert result["error_code"] == result["error"] == "snapshot_resolution_failed"
        assert result["snapshot_id"] == "abc1234"
        assert result["unresolved_paths"] == ["a.py"]
        assert result["expansion_warnings"] == ["w"]
        assert "repo_root" in result
        assert (result["exit_code"], result["verdict"], result["confidence"]) == (2, "unclear", 0.0)


class TestAudit:
    @pytest.mark.asyncio
    async def test_not_found(self):
        result = await _audit_raising(TranscriptNotFoundError("ver_abc123"))
        assert result["error_code"] == "verification_not_found"
        assert result["error"] == "Verification not found: ver_abc123"
        assert result["verification_id"] == "ver_abc123"

    @pytest.mark.asyncio
    async def test_unexpected(self):
        result = await _audit_raising(RuntimeError("boom"))
        assert result["error_code"] == "internal_error"
        assert result["error_type"] == "RuntimeError"
        assert result["error"] == "Unexpected error: boom"
        assert result["verification_id"] == "ver_abc123"


class TestOneDefinition:
    def test_the_names_are_a_closed_documented_set(self):
        assert mcp_errors.ERROR_CODES == {
            "internal_error",
            "invalid_request",
            "invalid_snapshot",
            "blocking_evidence_too_large",
            "snapshot_resolution_failed",
            "verification_not_found",
        }
        guide = (SRC.parent.parent / "docs" / "guides" / "verify.md").read_text()
        for code in mcp_errors.ERROR_CODES:
            assert f"`{code}`" in guide, f"{code} is not in the verify guide"
        assert "`error_code`" in guide and "`error_type`" in guide

    def test_the_helper_does_not_import_the_server(self):
        tree = ast.parse((SRC / "verification" / "mcp_errors.py").read_text())
        names = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                names.add(node.module or "")
            elif isinstance(node, ast.Import):
                names.update(a.name for a in node.names)
        assert not any("mcp_server" in n for n in names)

    def test_verify_and_audit_build_no_error_result_by_hand(self):
        """Anywhere in either tool, not only in an except branch."""
        tree = ast.parse((SRC / "mcp_server.py").read_text())
        tools = [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.AsyncFunctionDef) and node.name in {"verify", "audit"}
        ]
        assert {t.name for t in tools} == {"verify", "audit"}
        offenders = [
            (tool.name, inner.lineno)
            for tool in tools
            for inner in ast.walk(tool)
            if isinstance(inner, ast.Dict)
            and any(isinstance(k, ast.Constant) and k.value == "error" for k in inner.keys)
        ]
        assert offenders == []
