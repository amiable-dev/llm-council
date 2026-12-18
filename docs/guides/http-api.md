# HTTP API Guide

Use LLM Council as an HTTP server with REST API and SSE streaming.

## Installation

```bash
pip install "llm-council-core[http]"
```

## Quick Start

```bash
# Set your API keys
export OPENROUTER_API_KEY=sk-or-v1-...
export LLM_COUNCIL_API_TOKEN=$(openssl rand -hex 16)

# Start server
llm-council serve --port 8000
```

The server listens on `127.0.0.1` by default, so only this machine can reach it. To accept connections from other machines or from another container, pass `--host 0.0.0.0`, and set `LLM_COUNCIL_API_TOKEN` when you do: without a token, anyone who can reach the port can run councils on your API key. The bundled Docker, Railway and Render configurations already pass `--host 0.0.0.0`.

## Authentication

When `LLM_COUNCIL_API_TOKEN` is set, all protected endpoints require Bearer token authentication:

```bash
curl -X POST http://localhost:8000/v1/council/run \
  -H "Authorization: Bearer YOUR_API_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"prompt": "What is 2+2?"}'
```

!!! warning "Security"
    Without `LLM_COUNCIL_API_TOKEN` set, the API allows unauthenticated access. This is useful for local development but **never deploy publicly without setting a token**.

## Endpoints

### GET /health

Health check endpoint. **Does not require authentication.**

```bash
curl http://localhost:8000/health
```

**Response:**
```json
{"status": "ok", "service": "llm-council-local"}
```

### POST /v1/council/run

Run a full council deliberation. **Requires authentication.**

```bash
curl -X POST http://localhost:8000/v1/council/run \
  -H "Authorization: Bearer YOUR_API_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "prompt": "What are best practices for error handling?",
    "verdict_type": "synthesis"
  }'
```

**Request Body:**

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `prompt` | string | **Yes** | The question to deliberate |
| `models` | string[] | No | List of models (uses defaults if omitted) |
| `api_key` | string | No | OpenRouter API key (overrides env var) |
| `verdict_type` | string | No | `synthesis` (default), `binary`, or `tie_breaker`, in any letter case. An unknown value runs as `synthesis` and the response says so in `metadata.verdict_type_fallback`; it will be rejected in 2.0.0 |
| `include_dissent` | boolean | No | Include minority opinions (default: false) |
| `webhook_url` | string | No | URL for webhook notifications — see [Webhook destinations](#webhook-destinations) |
| `webhook_events` | string[] | No | Events to subscribe to (default `council.complete`, `council.error`) — see [Webhook events](#webhook-events) |
| `webhook_secret` | string | No | HMAC secret for webhook verification |
| `evidence` | object[] | No | Caller-supplied grounding context (#619, ADR-042) — see below |

**Caller-supplied evidence.** Each item: `source` (required, `tool@version`-style
name), `content` (required), optional `format` (`markdown`/`json`/`text`),
`evidence_id`, `strength`. Items are rendered into the prompt for the whole
council, fenced as data, under the high-tier evidence budget (10K chars —
whole items dropped when over budget, never truncated). This endpoint has no
pass/fail gate, so `strength="blocking"` is downgraded to informational with an
explicit warning (use `/verify` for gate semantics). When evidence is supplied,
the response's `metadata.evidence` carries `summary` (per-item
`rendered`/`dropped_budget` status + `downgraded` flag), `warnings`, and
`metrics` — evidence ids and sizes only, never bodies. Invalid items are a 422.

**Response:**
```json
{
  "stage1": [
    {"model": "openai/gpt-4o", "response": "..."},
    {"model": "anthropic/claude-3.5-sonnet", "response": "..."}
  ],
  "stage2": [
    {"reviewer": "openai/gpt-4o", "rankings": [...], "raw_evaluation": "..."}
  ],
  "stage3": {
    "synthesis": "Final synthesized answer...",
    "chairman": "anthropic/claude-3.5-sonnet"
  },
  "metadata": {
    "aggregate_rankings": [...],
    "label_to_model": {...}
  }
}
```

### GET /v1/council/stream

Stream council events via Server-Sent Events (SSE). **Requires authentication.** A streamed consult has an overall deadline of 180 seconds; see [Time limit](streaming.md#time-limit).

```bash
curl -N "http://localhost:8000/v1/council/stream?prompt=What+is+AI" \
  -H "Authorization: Bearer YOUR_API_TOKEN"
```

**Query Parameters:**

| Parameter | Required | Description |
|-----------|----------|-------------|
| `prompt` | **Yes** | The question to deliberate |
| `models` | No | Comma-separated list of models |
| `stream_tokens` | No | Also stream chairman tokens as `synthesis.delta` events |
| `api_key` | No | **Deprecated.** OpenRouter API key. A URL is written to logs; use the header or POST below |

**Sending your own OpenRouter key.** Put it in the `X-OpenRouter-API-Key` header, not the URL:

```bash
curl -N "http://localhost:8000/v1/council/stream?prompt=What+is+AI" \
  -H "X-OpenRouter-API-Key: sk-or-v1-..."
```

The `api_key` query parameter still works. A response that used it carries `Deprecation: true`, and the server masks the value in its own access log. A proxy in front of the server still logs the URL as it arrives.

### POST /v1/council/stream

The same event stream, with the request in a JSON body. Use this from a browser: `EventSource` cannot send headers or a body, but `fetch` can read a streamed response.

```bash
curl -N -X POST "http://localhost:8000/v1/council/stream" \
  -H "Content-Type: application/json" \
  -d '{"prompt": "What is AI?", "api_key": "sk-or-v1-...", "stream_tokens": false}'
```

| Field | Required | Description |
|-------|----------|-------------|
| `prompt` | **Yes** | The question to deliberate |
| `models` | No | Comma-separated list of models |
| `api_key` | No | OpenRouter API key (or send `X-OpenRouter-API-Key`, or set `OPENROUTER_API_KEY` on the server) |
| `stream_tokens` | No | Also stream chairman tokens as `synthesis.delta` events |

## Requests from browsers and other hosts

A server started **without** `LLM_COUNCIL_API_TOKEN` accepts council requests (`/v1/council/run` and both stream endpoints) only when they are addressed to this machine and are not made for another website:

- The `Host` header must be a name listed in `LLM_COUNCIL_SERVE_ALLOWED_HOSTS`, or `localhost` or a loopback address on a connection that comes from this machine.
- A request a browser makes for another website is refused: `Sec-Fetch-Site: cross-site` (or `same-site` on an allowlisted name, where a sibling subdomain is another site), or an `Origin` that is not loopback, an allowed host, or listed in `LLM_COUNCIL_SERVE_ALLOWED_ORIGINS`.

Anything else gets `403`. Without this, any web page you visited could run councils on your key. `/health` and the server card are not affected.

| You run | What to set |
|---------|-------------|
| `llm-council serve` and call it with `curl` or a script on the same machine | Nothing |
| A local web page on another port (`http://localhost:3000`) | Nothing for the request to be accepted. The server sends no CORS headers, so the page cannot read the answer: serve the page from the same origin or put both behind one proxy |
| A tokenless container (`docker run -p 8000:8000`) called from its host | `LLM_COUNCIL_API_TOKEN` (recommended), or `LLM_COUNCIL_SERVE_ALLOWED_HOSTS=localhost`: the connection arrives from Docker's bridge address, not loopback |
| A server others reach by name or IP | `LLM_COUNCIL_API_TOKEN` (recommended), or `LLM_COUNCIL_SERVE_ALLOWED_HOSTS=council.example.com` |
| A web app whose own server proxies requests to a tokenless council server | Also `LLM_COUNCIL_SERVE_ALLOWED_ORIGINS=https://app.example.com`, since the browser's `Origin` is the app's |

A server **with** a token does not apply these checks; the token decides.

**These checks are not authentication.** They read headers, which a browser sets honestly and any other program can set as it likes. A script on another machine that forges `Host: localhost` is refused, because its connection is not from this machine; one that sends a name you allowlisted is served, and so is anyone coming through a local proxy that rewrites `Host` to `localhost`. If anything other than this machine can reach the port, set `LLM_COUNCIL_API_TOKEN`.

The cross-site check depends on a header browsers send only to `https` and `localhost` addresses. A tokenless server allowlisted under a plain-`http` name or LAN address is not protected from a cross-site `GET`; set the token there.

## Limits

By default the server accepts a prompt of any length, any number of models, and any number of runs at once. If people other than you can use it, set limits:

| Variable | Bounds | Over the limit |
|----------|--------|----------------|
| `LLM_COUNCIL_SERVE_MAX_PROMPT_CHARS` | Prompt length, in characters | `413` |
| `LLM_COUNCIL_SERVE_MAX_MODELS` | Models named in one request | `422` |
| `LLM_COUNCIL_SERVE_MAX_CONCURRENT` | Council runs in progress at once in this process | `429` with `Retry-After` |

They apply to `/v1/council/run` and both stream endpoints. Each is off when unset or `0`. A value that is not a whole number makes those endpoints answer `503` naming the variable, so a typo cannot silently mean "no limit".

What each one counts: the prompt limit measures `prompt` only (`evidence` has its own budget), and the model limit counts the models a request names, so a request that names none runs your configured council whatever its size. None of them limits the size of the HTTP request body itself; put a body-size limit on the proxy in front of the server.

Two things these do not do. The concurrency limit is per process: with several workers or instances, each has its own count. And none of them is a spending cap or a per-caller rate limit; for those use the budget settings, your provider's limits, or a proxy in front of the server.

## SSE Events

| Event | Description |
|-------|-------------|
| `council.deliberation_start` | Council execution starting |
| `council.stage1.complete` | Stage 1 responses collected |
| `council.stage2.complete` | Stage 2 rankings complete |
| `council.complete` | Final synthesis ready (includes full result) |
| `council.error` | An error occurred. When the run raised, `error` is a fixed message naming the `request_id`; the detail is in the server log |

## Client Examples

### JavaScript (Browser)

```javascript
const token = 'YOUR_API_TOKEN';
const url = new URL('/v1/council/stream', 'http://localhost:8000');
url.searchParams.set('prompt', 'What is the meaning of life?');

const source = new EventSource(url, {
  headers: { 'Authorization': `Bearer ${token}` }
});

source.addEventListener('council.complete', (e) => {
  const result = JSON.parse(e.data);
  console.log('Answer:', result.result.synthesis);
  source.close();
});

source.addEventListener('council.error', (e) => {
  console.error('Error:', JSON.parse(e.data));
  source.close();
});
```

### Python

```python
import httpx

response = httpx.post(
    "http://localhost:8000/v1/council/run",
    headers={"Authorization": "Bearer YOUR_API_TOKEN"},
    json={"prompt": "What is 2+2?"}
)
result = response.json()
print(result["stage3"]["synthesis"])
```

### cURL with Webhook

```bash
curl -X POST http://localhost:8000/v1/council/run \
  -H "Authorization: Bearer YOUR_API_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "prompt": "Review this code for security issues",
    "verdict_type": "binary",
    "webhook_url": "https://your-n8n.example.com/webhook/council",
    "webhook_secret": "your-hmac-secret"
  }'
```

### Webhook events

`POST /v1/council/run` delivers three events to `webhook_url`:

| Event | When | `data` |
|-------|------|--------|
| `council.deliberation_start` | The run begins | `query` (first 100 characters), `models` |
| `council.complete` | The run produced an answer | `status`, `model_count`, `cache_hit`, `result` (`stage1`, `stage2`, `stage3`) |
| `council.error` | The run raised, or every model failed | `status`, `error`, and `error_type` when it raised. When it raised, `error` is a fixed message, never the exception's text; the detail is in the server log |

Every event carries the same `request_id`, and the terminal events carry `duration_ms`.

Webhooks are delivered in the background. The HTTP response does not wait for your receiver, so it can arrive before `council.complete` does, and a slow or failing receiver does not slow the run. Each event is attempted up to `LLM_COUNCIL_WEBHOOK_RETRIES` times with a `LLM_COUNCIL_WEBHOOK_TIMEOUT` second timeout.

Per-stage events (`stage1.response`, `stage2.review` and so on) are available from `GET /v1/council/stream`, not from this endpoint.

### Webhook destinations

The server connects to the `webhook_url` a caller supplies, so the destination is restricted:

- **It must be `https` and resolve to public addresses.** Loopback, private, link-local and cloud-metadata addresses are refused, whether written as a literal or reached through a DNS name. The server connects to the address it checked, and does not follow redirects.
- **A server without `LLM_COUNCIL_API_TOKEN` refuses caller-supplied webhooks** with `403`, because anyone who can reach the port could otherwise point it at a third party.
- **`LLM_COUNCIL_WEBHOOK_ALLOWED_HOSTS` is the operator's exception to both rules.** List `host` or `host:port` entries (comma-separated, exact match) to permit a private or plain-http destination, such as a local n8n:

```bash
export LLM_COUNCIL_WEBHOOK_ALLOWED_HOSTS=localhost:5678,n8n
```

A URL that can be rejected without a DNS lookup returns `400`. A name that resolves to a non-public address is accepted by the request and then not delivered; the server logs the refusal.

## Verdict Types

| Type | Description | Use Case |
|------|-------------|----------|
| `synthesis` | Natural language synthesis (default) | General questions |
| `binary` | Go/no-go decision (approved/rejected) | Code review, approvals |
| `tie_breaker` | Chairman resolves deadlocked decisions | Close votes |

## Error Responses

| Status | Description |
|--------|-------------|
| 400 | Missing required field, invalid request, or a `webhook_url` that is not permitted |
| 401 | Missing or invalid API token. Carries `WWW-Authenticate: Bearer` |
| 403 | `webhook_url` supplied to a server with no `LLM_COUNCIL_API_TOKEN` and the host is not in `LLM_COUNCIL_WEBHOOK_ALLOWED_HOSTS` |
| 500 | The run raised. The body is `Council deliberation failed. Reference: <id> (details are in the server log).`; the exception's text is written to the server log under that reference, never returned |

**Example error:**
```json
{
  "detail": "Invalid or missing API token. Provide Authorization: Bearer <token>"
}
```

## Deployment

For production deployment, see:

- [Railway Deployment](../deployment/railway.md)
- [Render Deployment](../deployment/render.md)
- [Local Docker](../deployment/local.md)
