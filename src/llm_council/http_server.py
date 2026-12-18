"""Minimal HTTP server for LLM Council (ADR-009).

This module provides a stateless, single-tenant HTTP server for local development
and third-party integrations (LangChain, Vercel AI SDK).

Design principles (per ADR-009):
- Stateless: No database, no persistent storage
- Single-tenant: No multi-user auth (optional basic token only)
- BYOK: API keys passed in request or read from environment
- Ephemeral: Logs go to stdout

Usage:
    pip install "llm-council-core[http]"
    llm-council serve

Or programmatically:
    from llm_council.http_server import app
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8000)
"""

import hmac
import logging
from contextlib import asynccontextmanager
import os
import uuid
from typing import Any, AsyncIterator, Dict, List, Optional

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Security
from fastapi.responses import StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

from llm_council import access_log, http_guard, http_limits
from llm_council.council import run_full_council
from llm_council.unified_config import (
    set_request_api_key,
    clear_request_api_keys,
    get_api_key,
)


# Security scheme for Bearer token authentication (ADR-038)
security = HTTPBearer(auto_error=False)


def get_api_token() -> Optional[str]:
    """Get the configured API token from environment.

    Returns None if no token is configured, meaning auth is optional.
    """
    token = os.environ.get("LLM_COUNCIL_API_TOKEN")
    # Treat empty string as not configured
    return token if token else None


async def verify_token(
    credentials: Optional[HTTPAuthorizationCredentials] = Security(security),
) -> None:
    """Verify the Bearer token if LLM_COUNCIL_API_TOKEN is configured.

    ADR-038 Security Requirement:
    - If LLM_COUNCIL_API_TOKEN is set, all protected endpoints require auth
    - If not set, auth is optional (backwards compatible)
    - Health endpoint bypasses this check entirely

    Raises:
        HTTPException: 401 if token is required but missing/invalid
    """
    api_token = get_api_token()

    # No token configured = auth not required (backwards compatible)
    if api_token is None:
        return

    # Token configured = auth required
    if credentials is None:
        raise HTTPException(
            status_code=401,
            detail="Invalid or missing API token. Provide Authorization: Bearer <token>",
            headers={"WWW-Authenticate": "Bearer"},
        )

    # #656: constant-time, like webhooks/hmac_auth.py. `!=` stops at the first
    # differing byte, which is the textbook timing side channel. Compared as
    # UTF-8 bytes, because compare_digest raises TypeError on a non-ASCII str.
    if not hmac.compare_digest(
        credentials.credentials.encode("utf-8"), api_token.encode("utf-8")
    ):
        raise HTTPException(
            status_code=401,
            detail="Invalid or missing API token. Provide Authorization: Bearer <token>",
            headers={"WWW-Authenticate": "Bearer"},
        )


# Dependency for protected endpoints
auth_dependency = Depends(verify_token)


async def refuse_other_websites(request: Request) -> None:
    """GHSA-8cv5-m2vr-jq7w: with no API token, take council requests only from
    this machine or an allowlisted host, and never on behalf of another website.

    A server with a token is unchanged; the token is the control there.
    """
    if get_api_token() is not None:
        return
    allowed_hosts, allowed_origins = http_guard.allowed_from_env(os.environ)
    reason = http_guard.refusal(
        peer=request.client.host if request.client else None,
        host=request.headers.get("host"),
        origin=request.headers.get("origin"),
        sec_fetch_site=request.headers.get("sec-fetch-site"),
        allowed_hosts=allowed_hosts,
        allowed_origins=allowed_origins,
    )
    if reason is not None:
        raise HTTPException(status_code=403, detail=reason)


origin_dependency = Depends(refuse_other_websites)

logger = logging.getLogger(__name__)

# GHSA-7xfc-m2wc-35q7: mask `api_key=` in uvicorn's access log, however the app
# is started.
access_log.install()

# #804: optional limits on prompt length, model count and runs in progress.
_slots = http_limits.Slots()


def _check_size(prompt: str, models: Any) -> http_limits.Limits:
    """Refuse a request that is larger than the operator allows. Runs before
    anything else, so every surface answers an oversized request the same way."""
    try:
        limits = http_limits.from_env(os.environ)
    except http_limits.Misconfigured as error:
        logger.error("%s", error)
        raise HTTPException(status_code=503, detail=str(error)) from None
    refused = http_limits.refusal(
        prompt=prompt, model_count=http_limits.count_models(models), limits=limits
    )
    if refused is not None:
        raise HTTPException(status_code=refused.status, detail=refused.reason)
    return limits


def _take_slot(limits: http_limits.Limits) -> None:
    """Count this as a run in progress, or refuse when the server is full. The
    caller must `_slots.give()` when the run ends."""
    if not _slots.take(limits.max_concurrent):
        raise HTTPException(
            status_code=429,
            detail=(
                f"This server is already running as many councils as it allows "
                f"({limits.max_concurrent}, set by {http_limits.CONCURRENT_ENV}). Try again shortly."
            ),
            headers={"Retry-After": str(http_limits.RETRY_AFTER_SECONDS)},
        )


class _CountedStream(StreamingResponse):
    """A stream that gives its slot back however it ends: completed, failed
    midway, or the client went away."""

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            _slots.give()


#: Where a caller sends their own OpenRouter key without putting it in the URL.
API_KEY_HEADER = "X-OpenRouter-API-Key"
_QUERY_KEY_DEPRECATED = (
    f"The api_key query parameter is deprecated: a URL is written to logs. Send "
    f"the key in the {API_KEY_HEADER} header, or POST /v1/council/stream."
)
from llm_council.webhooks.sse import council_event_generator, get_sse_headers
from llm_council.webhooks.run_session import drain_webhook_deliveries
from llm_council.webhooks.types import WebhookConfig
from llm_council.webhooks.url_guard import (
    ALLOWED_HOSTS_ENV,
    WebhookTargetError,
    check_webhook_url,
    is_allowlisted,
)
from llm_council.verdict import VerdictType
from llm_council.consult_evidence import prepare_consult_evidence
from llm_council.tier_contract import create_tier_contract
from llm_council.verification.schemas import EvidenceItem

# FastAPI app instance
from llm_council import __version__ as _package_version

@asynccontextmanager
async def _lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """#739: give in-flight background webhook deliveries a moment on shutdown."""
    yield
    await drain_webhook_deliveries()


app = FastAPI(
    lifespan=_lifespan,
    title="LLM Council",
    description=(
        "Multi-LLM deliberation over HTTP: 3-stage council runs "
        "(POST /v1/council/run), live SSE streaming with per-model events and "
        "opt-in chairman token streaming (GET /v1/council/stream), and MCP "
        "Server Card discovery. Stateless, single-tenant, BYOK (ADR-009): "
        "keys come from the request or server environment."
    ),
    version=_package_version,
    docs_url="/docs",
    redoc_url="/redoc",
    openapi_url="/openapi.json",
    openapi_tags=[
        {"name": "Council", "description": "Run and stream 3-stage deliberations"},
        {"name": "Health", "description": "Liveness for load balancers"},
        {"name": "Discovery", "description": "MCP Server Card (ADR-045 / SEP-2127)"},
    ],
)


class CouncilRequest(BaseModel):
    """Request body for council deliberation."""

    prompt: str = Field(..., description="The question to deliberate")
    models: Optional[List[str]] = Field(
        default=None, description="Optional list of models (uses defaults if omitted)"
    )
    api_key: Optional[str] = Field(
        default=None, description="OpenRouter API key (or set OPENROUTER_API_KEY env)"
    )
    # Webhook configuration (ADR-025a Issue #76)
    webhook_url: Optional[str] = Field(
        default=None, description="URL to receive webhook notifications"
    )
    webhook_events: Optional[List[str]] = Field(
        default=None,
        description="Events to subscribe to (default: council.complete, council.error)",
    )
    webhook_secret: Optional[str] = Field(
        default=None, description="HMAC secret for webhook signature verification"
    )
    # ADR-025b Jury Mode
    verdict_type: Optional[str] = Field(
        default="synthesis",
        description="Type of verdict: 'synthesis' (default), 'binary' (approved/rejected), or 'tie_breaker'",
    )
    include_dissent: Optional[bool] = Field(
        default=False, description="Extract minority opinions from Stage 2 evaluations (ADR-025b)"
    )
    # #619 (ADR-042): caller-supplied grounding context
    evidence: Optional[List[EvidenceItem]] = Field(
        default=None,
        description=(
            "Caller-supplied grounding context (#619, ADR-042): items with "
            "source (tool@version charset), content, optional format/"
            "evidence_id/strength. Rendered into the prompt for the whole "
            "council under the high-tier evidence budget (10K chars; whole "
            "items dropped, never truncated). strength='blocking' is "
            "downgraded to informational with an explicit warning — this "
            "endpoint has no gate; use /verify for gate semantics. "
            "Dispositions returned under metadata.evidence."
        ),
    )


class UsageSummary(BaseModel):
    """ADR-011 cost/token accounting for a council run.

    ``total`` and each ``by_stage`` / ``by_model`` entry carry
    ``prompt_tokens``, ``completion_tokens``, ``total_tokens``, ``cost_usd``
    (USD; 0 when no provider cost was reported), and ``cached_tokens``.
    """

    by_stage: Dict[str, Any] = Field(default_factory=dict, description="Usage per stage")
    by_model: Dict[str, Any] = Field(
        default_factory=dict, description="Usage per model (reviewer-primary attribution)"
    )
    total: Dict[str, Any] = Field(default_factory=dict, description="Grand total across stages")


class CouncilResponse(BaseModel):
    """Response from council deliberation."""

    stage1: List[Dict[str, Any]] = Field(..., description="Individual model responses")
    stage2: List[Dict[str, Any]] = Field(..., description="Peer review rankings")
    stage3: Dict[str, Any] = Field(..., description="Final synthesis")
    metadata: Dict[str, Any] = Field(..., description="Aggregate rankings and config")
    usage: Optional[UsageSummary] = Field(
        None, description="ADR-011 cost/token accounting (also present under metadata.usage)"
    )


class HealthResponse(BaseModel):
    """Health check response."""

    status: str
    service: str


@app.get("/health", response_model=HealthResponse, tags=["Health"])
async def health() -> HealthResponse:
    """Health check endpoint.

    Returns service status for load balancers and monitoring.
    """
    return HealthResponse(status="ok", service="llm-council-local")


@app.get("/.well-known/mcp/server-card.json", tags=["Discovery"])
@app.get("/server-card", tags=["Discovery"])
async def server_card() -> dict:
    """MCP Server Card (ADR-045 P2, SEP-2127).

    Public discovery metadata generated from the live tool registry — served
    at both the experimental-extension path (/server-card) and the SEP-1649
    well-known path. Unauthenticated by design (like /health): it describes
    the server and exposes no session data.
    """
    from .server_card import build_server_card

    return build_server_card()


def _authorize_request_webhook(url: str) -> None:
    """May this request name ``url`` as a webhook destination? (GHSA-r7rh-j9cj-h9hh)

    The server connects to whatever URL the caller supplies, so:

    - With no ``LLM_COUNCIL_API_TOKEN`` the caller is anyone who can reach the
      port. They may only name a destination the operator allowlisted (403).
    - Any caller is refused a URL the guard can reject without a DNS lookup —
      bad scheme, plain http, a private/loopback literal (400). Names are
      resolved and re-checked at dispatch (``webhooks/url_guard.py``).

    The detail never echoes the URL.
    """
    if is_allowlisted(url):
        return
    if get_api_token() is None:
        raise HTTPException(
            status_code=403,
            detail=(
                "Caller-supplied webhooks are disabled on an unauthenticated server. "
                "Set LLM_COUNCIL_API_TOKEN, or list the webhook host in "
                f"{ALLOWED_HOSTS_ENV}."
            ),
        )
    from llm_council.webhooks.dispatcher import webhook_settings

    try:
        check_webhook_url(url, https_only=webhook_settings()[2])
    except WebhookTargetError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None


@app.post(
    "/v1/council/run",
    response_model=CouncilResponse,
    tags=["Council"],
    dependencies=[auth_dependency, origin_dependency],
)
async def council_run(request: CouncilRequest) -> CouncilResponse:
    """Run the full council deliberation.

    Executes the 3-stage council process:
    1. Stage 1: Collect individual model responses
    2. Stage 2: Peer review and ranking
    3. Stage 3: Chairman synthesis

    API key can be provided in the request body or via OPENROUTER_API_KEY
    environment variable.
    """
    _take_slot(_check_size(request.prompt, request.models))
    try:
        return await _council_run(request)
    finally:
        _slots.give()


async def _council_run(request: CouncilRequest) -> CouncilResponse:
    # BYOK: Use provided key or fall back to environment (via unified config)
    api_key = request.api_key or get_api_key("openrouter")
    if not api_key:
        raise HTTPException(
            status_code=400,
            detail="API key required. Pass 'api_key' in request or set OPENROUTER_API_KEY environment variable.",
        )

    # Build webhook config if URL provided (ADR-025a Issue #76)
    webhook_config = None
    if request.webhook_url:
        _authorize_request_webhook(request.webhook_url)
        webhook_config = WebhookConfig(
            url=request.webhook_url,
            events=request.webhook_events or ["council.complete", "council.error"],
            secret=request.webhook_secret,
        )

    # Parse verdict_type (ADR-025b)
    verdict_type_fallback: Optional[Dict[str, Any]] = None
    try:
        verdict_type_enum = VerdictType(
            request.verdict_type.lower() if request.verdict_type else "synthesis"
        )
    except ValueError:
        # #805: rejecting an unknown value is a breaking change (2.0.0). Until
        # then it still runs as synthesis, and the caller is told.
        verdict_type_enum = VerdictType.SYNTHESIS
        verdict_type_fallback = {
            "used": VerdictType.SYNTHESIS.value,
            "accepted": [v.value for v in VerdictType],
        }
        logger.warning("POST /v1/council/run: unknown verdict_type, running as synthesis")

    # #619 (ADR-042): caller-supplied evidence — already schema-validated by
    # FastAPI (typed field ⇒ 422 on bad items); budget + render at the entry
    # surface. This endpoint has no confidence tiers, so the budget uses the
    # high tier (the full council this endpoint runs). No evidence ⇒ the
    # prompt is byte-identical.
    evidence_prep = None
    effective_prompt = request.prompt
    if request.evidence:
        evidence_prep = prepare_consult_evidence(
            [e.model_dump() for e in request.evidence], "high"
        )
        if evidence_prep:
            effective_prompt = request.prompt + evidence_prep["section"]

    # Set the request-scoped key (a ContextVar) only here, immediately before
    # the block whose `finally` clears it: nothing between the two can raise
    # and leave it set (#805).
    if request.api_key:
        set_request_api_key("openrouter", request.api_key)
    try:
        # #648: this endpoint has no confidence tier, but it runs the full
        # council — the same high tier the evidence budget above already
        # assumes. Sourcing the Stage 2/3 budgets from that contract is what
        # makes LLM_COUNCIL_TIMEOUT_MULTIPLIER reach this path; at multiplier
        # 1.0 the high tier's 90s per-model budget sits under the 120s floor,
        # so the effective budget is unchanged.
        # Resolved per request, inside the try, deliberately: a module-level
        # constant would freeze the import-time config (cf. #609), and a
        # construction failure belongs on the endpoint's error path, not as an
        # unhandled 500 (#650 gate).
        high_tier_per_model = create_tier_contract("high").per_model_timeout_ms / 1000

        # Run the full council deliberation
        stage1, stage2, stage3, metadata = await run_full_council(
            effective_prompt,
            models=request.models,
            per_model_timeout=high_tier_per_model,
            webhook_config=webhook_config,
            # #739: the response must not wait on the caller's webhook receiver.
            webhook_delivery="background",
            verdict_type=verdict_type_enum,
            include_dissent=request.include_dissent or False,
        )

        if evidence_prep:
            metadata = {
                **metadata,
                "evidence": {
                    "summary": evidence_prep["summary"],
                    "warnings": evidence_prep["warnings"],
                    "metrics": evidence_prep["metrics"],
                },
            }

        if verdict_type_fallback:
            metadata = {**metadata, "verdict_type_fallback": verdict_type_fallback}

        return CouncilResponse(
            stage1=stage1,
            stage2=stage2,
            stage3=stage3,
            metadata=metadata,
            usage=metadata.get("usage"),  # ADR-011: typed, OpenAPI-documented
        )
    except HTTPException:
        raise
    except Exception:
        # #803: the exception's text can carry URLs and request details. It
        # goes to the server log; the caller gets a reference to quote.
        reference = uuid.uuid4().hex[:12]
        logger.exception("Council deliberation failed (reference %s)", reference)
        raise HTTPException(
            status_code=500,
            detail=(
                f"Council deliberation failed. Reference: {reference} "
                "(details are in the server log)."
            ),
        ) from None
    finally:
        # Clear request-scoped API keys (cleanup for this async context)
        clear_request_api_keys()


@app.get(
    "/v1/council/stream",
    tags=["Council"],
    dependencies=[auth_dependency, origin_dependency],
)
async def council_stream(
    prompt: str = Query(..., description="The question to deliberate"),
    models: Optional[str] = Query(
        default=None, description="Comma-separated list of models (uses defaults if omitted)"
    ),
    api_key: Optional[str] = Query(
        default=None,
        deprecated=True,
        description=(
            "Deprecated: a URL is written to logs. Send the key in the "
            "X-OpenRouter-API-Key header, or use POST /v1/council/stream."
        ),
    ),
    stream_tokens: bool = Query(
        default=False,
        description="ADR-046 P2: also stream chairman synthesis tokens as synthesis.delta events",
    ),
    header_api_key: Optional[str] = Header(
        default=None,
        alias=API_KEY_HEADER,
        description="OpenRouter API key (or set OPENROUTER_API_KEY on the server)",
    ),
) -> StreamingResponse:
    """Stream council deliberation events via Server-Sent Events (SSE).

    This endpoint streams real-time events as the council progresses
    through its deliberation stages. Events are sent in SSE format.

    **Event Types** (every event carries the ADR-046 v1 envelope:
    `v`, `session_id`, `ts`, `seq`):
    - `council.deliberation_start`: Council execution starting
    - `stage1.response`: A model's stage-1 answer landed (model, response,
      latency_ms, usage) — one per model, as each completes
    - `council.stage1.complete`: Stage 1 responses collected
    - `stage2.review`: A reviewer's ranking landed (reviewer, ranking,
      parse_ok) — one per reviewer
    - `consensus.early_termination`: ADR-044 early-consensus fired
    - `council.stage2.complete`: Stage 2 rankings complete
    - `stage3.start`: Chairman synthesis starting (chairman)
    - `synthesis.delta`: Chairman tokens as generated (opt-in via
      `stream_tokens=true`; text) — assembles to the same final result
    - `council.complete`: Final synthesis ready (includes full result) — terminal
    - `council.error`: An error occurred — terminal

    **Example Client (JavaScript):**
    ```javascript
    const eventSource = new EventSource('/v1/council/stream?prompt=What+is+AI');
    eventSource.addEventListener('council.complete', (e) => {
        const data = JSON.parse(e.data);
        console.log('Result:', data.result.synthesis);
    });
    ```

    Send your own OpenRouter key in the `X-OpenRouter-API-Key` header, or set
    OPENROUTER_API_KEY on the server. A browser `EventSource` cannot set
    headers: use `fetch` with POST /v1/council/stream instead. The `api_key`
    query parameter still works but is deprecated (GHSA-7xfc-m2wc-35q7).
    """
    headers = get_sse_headers()
    if api_key:
        logger.warning("GET /v1/council/stream: the api_key query parameter is deprecated")
        headers = {
            **headers,
            "Deprecation": "true",
            "X-LLM-Council-Deprecated": _QUERY_KEY_DEPRECATED,
        }
    return _stream(prompt, models, header_api_key or api_key, stream_tokens, headers)


class CouncilStreamRequest(BaseModel):
    """Body of POST /v1/council/stream."""

    prompt: str = Field(..., description="The question to deliberate")
    models: Optional[str] = Field(
        default=None, description="Comma-separated list of models (uses defaults if omitted)"
    )
    api_key: Optional[str] = Field(
        default=None, description="OpenRouter API key (or set OPENROUTER_API_KEY on the server)"
    )
    stream_tokens: bool = Field(
        default=False, description="Also stream chairman synthesis tokens as synthesis.delta events"
    )


@app.post(
    "/v1/council/stream",
    tags=["Council"],
    dependencies=[auth_dependency, origin_dependency],
)
async def council_stream_post(
    request: CouncilStreamRequest,
    header_api_key: Optional[str] = Header(default=None, alias=API_KEY_HEADER),
) -> StreamingResponse:
    """Stream council deliberation events, with the request in the body.

    The same event stream as GET /v1/council/stream. Use this from a browser
    (`fetch` with a streamed response) or any client that should keep the
    caller's key out of the URL (GHSA-7xfc-m2wc-35q7).
    """
    return _stream(
        request.prompt,
        request.models,
        header_api_key or request.api_key,
        request.stream_tokens,
        get_sse_headers(),
    )


def _stream(
    prompt: str,
    models: Optional[str],
    caller_api_key: Optional[str],
    stream_tokens: bool,
    headers: Dict[str, str],
) -> StreamingResponse:
    limits = _check_size(prompt, models)
    # BYOK: the caller's key, or the server's (via unified config)
    effective_api_key = caller_api_key or get_api_key("openrouter")
    if not effective_api_key:
        raise HTTPException(
            status_code=400,
            detail=(
                f"API key required. Send it in the {API_KEY_HEADER} header or the POST "
                "body, or set OPENROUTER_API_KEY on the server."
            ),
        )
    _take_slot(limits)
    try:
        return _CountedStream(
            council_event_generator(prompt, models, effective_api_key, stream_tokens=stream_tokens),
            media_type="text/event-stream",
            headers=headers,
        )
    except BaseException:
        # No response exists to give the slot back when it ends.
        _slots.give()
        raise
