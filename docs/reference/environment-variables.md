# Environment Variables

> **Canonical reference** — drift-tested against the source: a test fails if
> code reads a variable missing here, or this page documents one that no
> longer exists (`tests/test_docs_drift.py`). Defaults marked *code* are
> internal defaults; several subsystems are configured in `llm_council.yaml`
> (ADR-031) with env vars as overrides.

## Common configurations

Starting points for the cases that come up most. Every variable used here has a
row in the tables below, which give the full behaviour and default.

**A hosted HTTP server (Railway, Render, Docker).** The two variables every
deployment needs. Set the token whenever the server is reachable from other
machines; without it, anyone who can reach the server can run councils on your
provider key.

```bash
OPENROUTER_API_KEY=sk-or-v1-your-key-here
LLM_COUNCIL_API_TOKEN=your-secure-token-here
```

**Sending webhooks to a receiver on a private network.** Webhooks go only to
public `https` destinations by default. Name the private or plain-http receiver
explicitly instead of turning the protection off.

```bash
LLM_COUNCIL_WEBHOOK_ALLOWED_HOSTS=localhost:5678,n8n.internal
```

**Choosing the council and the chairman.** Unset, each tier uses its own pool
and chairman. A value applies to every tier.

```bash
LLM_COUNCIL_MODELS=anthropic/claude-sonnet-5.6,google/gemini-3.8-flash,openai/gpt-6.2-sol
LLM_COUNCIL_CHAIRMAN=anthropic/claude-opus-5.6
LLM_COUNCIL_DEFAULT_TIER=balanced
```

**Slow provider days.** Scale every tier timeout instead of changing tiers.

```bash
LLM_COUNCIL_TIMEOUT_MULTIPLIER=1.5
```

**Capping spend.** Budget enforcement is off unless you turn it on.

```bash
LLM_COUNCIL_BUDGET_ENFORCEMENT=true
LLM_COUNCIL_BUDGET_MODE=STRICT
```

**Exporting metrics to StatsD.**

```bash
LLM_COUNCIL_METRICS_ENABLED=true
LLM_COUNCIL_METRICS_BACKEND=statsd
LLM_COUNCIL_STATSD_HOST=statsd.internal
LLM_COUNCIL_STATSD_PORT=8125
```

**Running without external metadata calls.** Uses the bundled model registry.

```bash
LLM_COUNCIL_OFFLINE=true
```

On Railway and Render, set these in the service's variables or environment
settings; see the [Railway](../deployment/railway.md) and
[Render](../deployment/render.md) guides. Locally, put them in `.env`.

## Configuration

| Variable | Description | Default |
|---|---|---|
| `LLM_COUNCIL_CONFIG` | Path to llm_council.yaml | ./llm_council.yaml |

## Gateways

| Variable | Description | Default |
|---|---|---|
| `LLM_COUNCIL_CIRCUIT_BREAKER` | Enable per-model circuit breaker (ADR-030) | true |
| `LLM_COUNCIL_CIRCUIT_MIN_REQUESTS` | Minimum requests before a breaker can trip | 10 |
| `LLM_COUNCIL_CIRCUIT_THRESHOLD` | Failure-rate threshold to open a breaker | 0.25 |
| `LLM_COUNCIL_DEFAULT_GATEWAY` | Default gateway (openrouter/requesty/direct) | openrouter |
| `LLM_COUNCIL_GATEWAY_FALLBACK_CHAIN` | Comma-separated gateway fallback order (ADR-023) | — |
| `ANTHROPIC_API_KEY` | Anthropic API key, used by the `direct` gateway | — |
| `GOOGLE_API_KEY` | Google API key, used by the `direct` gateway | — |
| `NOT_DIAMOND_API_KEY` | Not Diamond routing API key (ADR-020, optional) | — |
| `OPENAI_API_KEY` | OpenAI API key, used by the `direct` gateway | — |
| `OPENROUTER_API_KEY` | OpenRouter API key (primary gateway) | — |
| `REQUESTY_API_KEY` | Requesty API key | — |

## Council

| Variable | Description | Default |
|---|---|---|
| `LLM_COUNCIL_CHAIRMAN` | Chairman model override: unset ⇒ each tier's aggregator (quick haiku-5.5, balanced sonnet-5.6, high gpt-6.2-sol, reasoning opus-5.6; #734); a value applies to every tier (#725) | unset |
| `LLM_COUNCIL_CHAIRMAN_DISABLED` | Skip Stage 3 chairman synthesis; return the top-ranked Stage 1 response directly. **Never enable for BINARY-verdict use (`council-verify`/`council-gate`) — no verdict is computed, the verify API reports `verdict: unclear`, `unclear_reason: chairman_disabled`.** | false |
| `LLM_COUNCIL_EXCLUDE_SELF_VOTES` | Exclude self-votes in stage 2 | true |
| `LLM_COUNCIL_MAX_REVIEWERS` | Stratified sampling: max reviewers per response | all |
| `LLM_COUNCIL_MODE` | consensus or debate synthesis | consensus |
| `LLM_COUNCIL_MODELS` | Comma-separated council override | tier pool |
| `LLM_COUNCIL_NORMALIZER_MODEL` | Model used for style normalization | config |
| `LLM_COUNCIL_STYLE_NORMALIZATION` | Stage-1.5 style normalization | false |

## Tiers & routing

| Variable | Description | Default |
|---|---|---|
| `LLM_COUNCIL_DEFAULT_TIER` | Default confidence tier | high |
| `LLM_COUNCIL_FAST_PATH_CONFIDENCE_THRESHOLD` | Fast-path confidence threshold | 0.92 |
| `LLM_COUNCIL_FAST_PATH_ENABLED` | Confidence-gated single-model fast path (ADR-020) | false |
| `LLM_COUNCIL_FAST_PATH_MAX_QUERY_LENGTH` | Max query length eligible for fast path | code |
| `LLM_COUNCIL_FAST_PATH_MODEL` | Fast-path model | auto |
| `LLM_COUNCIL_MODELS_BALANCED` | Model pool override for the balanced tier (ADR-022) | config |
| `LLM_COUNCIL_MODELS_HIGH` | Model pool override for the high tier (ADR-022) | config |
| `LLM_COUNCIL_MODELS_QUICK` | Model pool override for the quick tier (ADR-022) | config |
| `LLM_COUNCIL_MODELS_REASONING` | Model pool override for the reasoning tier (ADR-022) | config |
| `LLM_COUNCIL_NOT_DIAMOND_CACHE_TTL` | Not Diamond cache TTL (s) | 300 |
| `LLM_COUNCIL_NOT_DIAMOND_TIMEOUT` | Not Diamond API timeout (s) | 5.0 |
| `LLM_COUNCIL_PROMPT_OPTIMIZATION_ENABLED` | Per-model prompt optimization (ADR-020) | false |
| `LLM_COUNCIL_ROLLBACK_DISAGREEMENT_THRESHOLD` | Rollback trigger: shadow disagreement | 0.08 |
| `LLM_COUNCIL_ROLLBACK_ENABLED` | Fast-path rollback metric tracking | true |
| `LLM_COUNCIL_ROLLBACK_ERROR_MULTIPLIER` | Rollback trigger: error-rate multiplier | code |
| `LLM_COUNCIL_ROLLBACK_ESCALATION_THRESHOLD` | Rollback trigger: user escalations | 0.15 |
| `LLM_COUNCIL_ROLLBACK_MIN_SAMPLES` | Min samples before rollback can trigger | code |
| `LLM_COUNCIL_ROLLBACK_WILDCARD_TIMEOUT_THRESHOLD` | Rollback trigger: wildcard timeout rate | code |
| `LLM_COUNCIL_ROLLBACK_WINDOW` | Rollback metrics window size | 100 |
| `LLM_COUNCIL_SHADOW_DISAGREEMENT_THRESHOLD` | Shadow disagreement alarm threshold | 0.08 |
| `LLM_COUNCIL_SHADOW_SAMPLING_RATE` | Shadow-sample rate for fast-path QA (ADR-020) | 0.05 |
| `LLM_COUNCIL_SHADOW_WINDOW_SIZE` | Shadow metrics rolling window | code |
| `LLM_COUNCIL_TIMEOUT_MULTIPLIER` | Scales **every** tier timeout — `total` and `per_model` for all tiers (`timeouts.multiplier`, clamped to 0.1–10.0). Since #648 it also reaches the consult path's Stage 2 / Stage 3 budgets, which are derived from the tier's per-model timeout. Not to be confused with the verify path's fixed `VERIFICATION_TIMEOUT_MULTIPLIER` (2.0, ADR-040), which is a code constant and not configurable | 1.0 |
| `LLM_COUNCIL_TRIAGE_ENABLED` | L2 triage layer (ADR-020) | false |
| `LLM_COUNCIL_USE_NOT_DIAMOND` | Enable Not Diamond routing (ADR-020) | false |
| `LLM_COUNCIL_WILDCARD_ENABLED` | Wildcard specialist selection (ADR-020) | false |

## Model intelligence

| Variable | Description | Default |
|---|---|---|
| `LLM_COUNCIL_DISCOVERY_ENABLED` | Background candidate discovery (ADR-028) | false |
| `LLM_COUNCIL_DISCOVERY_INTERVAL` | Discovery interval (s) | 300 |
| `LLM_COUNCIL_DISCOVERY_MIN_CANDIDATES` | Min candidates before discovery acts | 3 |
| `LLM_COUNCIL_MODEL_INTELLIGENCE` | Dynamic model metadata (ADR-026) | false |
| `LLM_COUNCIL_OFFLINE` | Force offline/static provider (ADR-026) | false |
| `LLM_COUNCIL_PERFORMANCE_STORE` | Performance index store path | code |
| `LLM_COUNCIL_PERFORMANCE_TRACKING` | Internal performance index (ADR-026 P3) | true |
| `LLM_COUNCIL_REASONING_ENABLED` | Reasoning effort levels (ADR-026 P2). Since #833 this is also the off switch for the effort verify and gate send to first-stage reviewers at the `balanced` and `high` tiers: `false` sends no reasoning setting, and requests are exactly what they were. | true |
| `LLM_COUNCIL_VERIFY_OUTPUT_CAP` | #834: send an output limit (`max_tokens`) on verify and gate calls at the `balanced` and `high` tiers: 36,000 tokens for a first-stage review, 26,000 for a peer review, 12,000 for the chairman, reasoning included. It lowers the credit the provider holds for each running call. An answer that reaches the limit is reported as `truncated`. Numbers and tiers: `verification.output_cap` in the config file. | false |

## Compute-optimal (ADR-044)

| Variable | Description | Default |
|---|---|---|
| `LLM_COUNCIL_EARLY_CONSENSUS` | Early consensus termination (ADR-044 P2; off = shadow) | false |
| `LLM_COUNCIL_GRADUATED_DEPTH` | Graduated deliberation depth (ADR-044 P3): active mini→full ladder, gated on shadow telemetry review. Shadow telemetry itself (`.council/depth/decisions.jsonl`, "was full depth necessary?") is always recorded regardless of this flag — numeric signals only, soft-fail, response unchanged. See the [Deliberation Depth guide](../guides/deliberation-depth.md) | false |
| `LLM_COUNCIL_PERFORMANCE_SELECTION` | Blend live index into selection (ADR-044 P1) | false |

## Cost & budget (ADR-011)

| Variable | Description | Default |
|---|---|---|
| `LLM_COUNCIL_BUDGET_ENFORCEMENT` | Budget enforcement opt-in (ADR-011 P4) | false |
| `LLM_COUNCIL_BUDGET_MODE` | STRICT / BALANCED / PERMISSIVE | BALANCED |
| `LLM_COUNCIL_COST_AWARE_SELECTION` | Cost-aware ranking opt-in (ADR-011 P3) | false |
| `LLM_COUNCIL_COST_SCALE` | Cost scoring algorithm | code |

## Frontier & audition

| Variable | Description | Default |
|---|---|---|
| `LLM_COUNCIL_AUDITION_ENABLED` | Model audition state machine (ADR-029) | true |
| `LLM_COUNCIL_AUDITION_EVAL_SESSIONS` | Evaluation sessions before full vote | 50 |
| `LLM_COUNCIL_AUDITION_MAX_SEATS` | Concurrent audition seats | 1 |
| `LLM_COUNCIL_AUDITION_SHADOW_SESSIONS` | Shadow sessions before probation | 10 |
| `LLM_COUNCIL_AUDITION_STORE` | Audition status store path | code |

## Evaluation

| Variable | Description | Default |
|---|---|---|
| `ACCURACY_CEILING_ENABLED` | Accuracy caps the weighted score (ADR-016) | true |
| `BIAS_AUDIT_ENABLED` | Per-session bias audit (ADR-015/031) | false |
| `BIAS_PERSISTENCE_ENABLED` | Cross-session bias storage (ADR-018/031) | false |
| `LLM_COUNCIL_HASH_SECRET` | HMAC secret for query hashing (RESEARCH consent) | a random per-install secret, created once (mode 0600) beside the bias store; hashing is skipped if it cannot be created, or if the file is a symlink, not yours, or readable or writable by anyone else (not 0600). A configured or persisted value must be at least 16 characters (#614) |
| `LLM_COUNCIL_HASH_SECRET_FILE` | Where that per-install secret lives | `hash_secret` beside the bias store |
| `LLM_COUNCIL_QUALITY_METRICS` | Output quality metrics (ADR-036): CSS / DDI / SAS annotation on the response. Annotation only — no verdict or control flow consumes it (#677), and a failure inside it can never fail a deliberation | true |
| `LLM_COUNCIL_QUALITY_TIER` | Tier gating for quality metrics | code |
| `RUBRIC_RANDOMIZE_DIMENSION_ORDER` | Permute the rubric criteria order per council call, so a judge's position preference does not apply systematically (#592). Off ⇒ byte-identical prompt | false |
| `RUBRIC_SCORING_ENABLED` | Multi-dimensional rubric scoring (ADR-016/031) | false |
| `SAFETY_GATE_ENABLED` | Safety pre-check gate (ADR-016/031) | false |

## Verification (ADR-047)

| Variable | Description | Default |
|---|---|---|
| `LLM_COUNCIL_SCREENING` | Screening judge: off / shadow / active (ADR-047 P3) | off |
| `LLM_COUNCIL_SCREEN_MAX_CHARS` | Screening eligibility: max content chars | 5000 |
| `LLM_COUNCIL_SCREEN_MIN_SCORE` | Screening unanimity minimum per dimension | 9 |
| `LLM_COUNCIL_STRUCTURED_FINDINGS` | ADR-051 structured findings channel: the chairman emits severity-tagged findings and the verdict is derived from them (`blocking_issues` = critical subset). Off by default — additive/opt-in until a later breaking default-ON flip | false |
| `LLM_COUNCIL_FILE_SELECTION` | ADR-053 Q1 verify file classification: `content` (**default since the #557 flip** — git's NUL heuristic + snapshot `.gitattributes`, reviews any text file incl. unlisted languages), `allowlist` (the pre-flip extension list — the one-var opt-out restoring old behavior exactly), or `shadow` (acts on allowlist, records what content would change to `.council/selection/decisions.jsonl`). Invalid ⇒ content. The secret denylist (#548) and garbage filter always run first regardless | content |
| `LLM_COUNCIL_REVIEW_SVG` | ADR-053 Q2: review `.svg` in `content` mode instead of omitting it as noise (SVG decodes as text but is usually a generated asset). Content-mode only — allowlist mode always reviews `.svg` via `TEXT_EXTENSIONS` | false |
| `LLM_COUNCIL_COVERAGE_POLICY` | ADR-053 #556 coverage clamp: **`clamp` is the default since the #557 flip** — a `pass` over an unreviewed changed/explicit file becomes `unclear(incomplete_coverage)`. `fail` raises a hard 422 instead; `warn` is the opt-out (receipt only, no verdict effect) and is **refused by `gate`** post-flip. Invalid ⇒ `clamp` | clamp |
| `LLM_COUNCIL_COVERAGE_ACK_REASONS` | ADR-053 #556: comma-separated omission reasons the operator pre-accepts, so the clamp ignores them. Unset ⇒ `binary,generated,vendored,too_large,ignored,noise` (the clamp then fires only on `non-text`/`not_found`/`truncated`/`denied_secret`). Explicit-origin omissions clamp regardless | (default set above) |
| `PATH` | The standard system search path. `verify` and `gate` find git here once and start it by its absolute path. Empty and relative entries (such as `.`) are ignored, so the repository under review cannot supply the git that runs (GHSA-v5x5-4w8j-gwvq). On Windows only `git.exe` is considered. If git is not in a directory listed by absolute path, the run stops with "git executable not found". | — |
| `LLM_COUNCIL_TRANSCRIPT_PATH` | Verification transcript root | .council/logs |

## Benchmark (ADR-048)

| Variable | Description | Default |
|---|---|---|
| `LLM_COUNCIL_BENCH_MAX_USD` | Bench per-run spend cap (ADR-048) | 2.00 |
| `LLM_COUNCIL_BENCH_MONTHLY_USD` | Bench month-to-date guard | 30.00 |
| `LLM_COUNCIL_BENCH_UNKNOWN_ITEM_USD` | Cap charge for unknown-cost items | 0.10 |

## MCP & serving

| Variable | Description | Default |
|---|---|---|
| `LLM_COUNCIL_API_TOKEN` | HTTP API bearer token | — |
| `LLM_COUNCIL_MCP_TASKS` | MCP Tasks kill-switch (ADR-045 P1) | enabled-when-supported |
| `LLM_COUNCIL_SERVE_ALLOWED_HOSTS` | Comma-separated host names a server with no `LLM_COUNCIL_API_TOKEN` accepts in the `Host` header from any address. `localhost` and loopback addresses are accepted without it, but only on a connection from this machine; list `localhost` here to reach a tokenless container from its host. Ignored when a token is set | — |
| `LLM_COUNCIL_SERVE_ALLOWED_ORIGINS` | Comma-separated origins (`https://app.example.com`) whose pages may call a server with no token. Ignored when a token is set | — |
| `LLM_COUNCIL_SERVE_MAX_PROMPT_CHARS` | Longest prompt `serve` accepts, in characters; a longer one gets `413`. Unset or `0` means no limit | no limit |
| `LLM_COUNCIL_SERVE_MAX_MODELS` | Most models one request to `serve` may name; more gets `422`. Unset or `0` means no limit | no limit |
| `LLM_COUNCIL_SERVE_MAX_CONCURRENT` | Most council runs in progress at once in one `serve` process; a request beyond that gets `429` with `Retry-After`. Unset or `0` means no limit | no limit |

## Caching

| Variable | Description | Default |
|---|---|---|
| `LLM_COUNCIL_PROMPT_CACHING` | Anthropic prompt-cache breakpoints + OpenRouter session affinity on the verify path (ADR-049 D2). Default ON — price-class-only change; set `false` to force byte-identical pre-D2 payloads | true |
| `LLM_COUNCIL_PROMPT_CACHE_TTL` | Prompt-cache TTL override: `5m` or `1h` (ADR-049 D5). Verify path defaults to `1h`, interactive paths to `5m`; invalid values fall back to the path default. Distinct from `LLM_COUNCIL_CACHE_TTL` (response cache, seconds) | per-path |
| `LLM_COUNCIL_LIVE_CACHE_PROBE` | Opt-in LIVE two-call cache probe test (~$0.05 real spend; never in CI) | false |
| `LLM_COUNCIL_CACHE` | Response cache | code |
| `LLM_COUNCIL_CACHE_DIR` | Cache directory | code |
| `LLM_COUNCIL_CACHE_TTL` | Cache TTL (s) | code |

## Observability

| Variable | Description | Default |
|---|---|---|
| `LLM_COUNCIL_METRICS_BACKEND` | none / statsd / prometheus | none |
| `LLM_COUNCIL_METRICS_ENABLED` | Metrics export (ADR-030) | false |
| `LLM_COUNCIL_STATSD_HOST` | StatsD host | localhost |
| `LLM_COUNCIL_STATSD_PORT` | StatsD port | 8125 |
| `LLM_COUNCIL_TELEMETRY` | Telemetry client | code |
| `LLM_COUNCIL_TELEMETRY_ENDPOINT` | Telemetry endpoint | code |

## PostHog LLM Analytics (ADR-050)

Opt-in emission of `$ai_generation` events to PostHog. Off by default — with no `POSTHOG_API_KEY` the emitter is disabled and behavior is byte-identical (the optional `posthog` SDK is never imported). Install with `pip install "llm-council-core[posthog]"`.

| Variable | Description | Default |
|---|---|---|
| `POSTHOG_API_KEY` | PostHog project API key (publishable `phc_` key). Presence enables emission | — (disabled) |
| `POSTHOG_HOST` | PostHog ingestion host. Use `https://us.i.posthog.com` for US Cloud | `https://eu.i.posthog.com` |

## Webhooks

| Variable | Description | Default |
|---|---|---|
| `LLM_COUNCIL_WEBHOOKS_ENABLED` | Webhook notifications (ADR-025) | false |
| `LLM_COUNCIL_WEBHOOK_ALLOWED_HOSTS` | Comma-separated `host` or `host:port` entries (exact match) the server may send webhooks to even when they are private, loopback or plain http — e.g. `localhost:5678,n8n`. Every other destination must be https and resolve to public addresses. Also the only destinations a caller may name when `LLM_COUNCIL_API_TOKEN` is unset | — (none) |
| `LLM_COUNCIL_WEBHOOK_HTTPS_ONLY` | Require `https` for webhook destinations. Fails safe: only an explicit `false`, `0`, `no` or `off` turns it off. Turning it off allows plain `http` to public hosts only; private and loopback destinations still need `LLM_COUNCIL_WEBHOOK_ALLOWED_HOSTS` | true |
| `LLM_COUNCIL_WEBHOOK_RETRIES` | Webhook retry attempts | 3 |
| `LLM_COUNCIL_WEBHOOK_TIMEOUT` | Webhook POST timeout (s) | 5.0 |

## Local models

| Variable | Description | Default |
|---|---|---|
| `LLM_COUNCIL_OLLAMA_BASE_URL` | Ollama endpoint (ADR-025) | http://localhost:11434 |
| `LLM_COUNCIL_OLLAMA_TIMEOUT` | Ollama timeout (s) | 120.0 |

## Misc

| Variable | Description | Default |
|---|---|---|
| `LLM_COUNCIL_SUPPRESS_WARNINGS` | Suppress security warnings | false |
