# Security Policy

## Supported Versions

We release patches for security vulnerabilities in the following versions:

| Version | Supported          |
| ------- | ------------------ |
| 1.6.x   | :white_check_mark: |
| 1.5.x   | :white_check_mark: |
| 1.4.x   | :white_check_mark: |
| 1.3.x   | :white_check_mark: |
| 1.2.x   | :white_check_mark: |
| 1.1.x   | :white_check_mark: |
| 1.0.x   | :white_check_mark: |
| 0.56.x  | :white_check_mark: |
| < 0.56  | :x:                |

Security fixes ship as patch releases on the latest minor. We do not backport to
unsupported minors; upgrade to a supported version.

## Reporting a Vulnerability

We take security seriously. If you discover a security vulnerability, please report it responsibly.

### How to Report

**Do NOT open a public GitHub issue for security vulnerabilities.**

Instead, please report vulnerabilities via one of these methods:

1. **GitHub Private Vulnerability Reporting** (Preferred)
   - Go to the [Security tab](https://github.com/amiable-dev/llm-council/security)
   - Click "Report a vulnerability"
   - Fill out the private security advisory form

2. **Email**
   - Send details to: security@amiable.dev
   - Use our PGP key for sensitive information (available upon request)

Private vulnerability reporting is enabled on this repository, so option 1 opens
a private channel visible only to maintainers.

### What to Include

Please include:

- Description of the vulnerability
- Steps to reproduce
- Affected versions
- Potential impact
- Any suggested fixes (optional)

### Response Timeline

- **Initial Response**: Within 48 hours
- **Status Update**: Within 7 days
- **Resolution Target**: Within 90 days (depending on severity)

### Disclosure Policy

- We will acknowledge your report within 48 hours
- We will provide a more detailed response within 7 days
- We will work with you to understand and resolve the issue
- We will credit you in the security advisory (unless you prefer anonymity)
- We ask that you give us reasonable time to address the issue before public disclosure

## Security Best Practices for Users

### API Key Security

- **Never commit API keys** to version control
- Use environment variables or secure key storage
- Rotate keys periodically
- Use the built-in keychain storage: `llm-council setup-key`

### Configuration Security

- Keep `.env` files in `.gitignore`
- Use `LLM_COUNCIL_SUPPRESS_WARNINGS=false` in production
- Set `LLM_COUNCIL_API_TOKEN` on any server reachable by others; without it, caller-supplied webhooks are refused, and so is every council request not addressed to `localhost` (see Network Security)
- Webhooks are delivered only to `https` destinations that resolve to public addresses; allowlist anything else with `LLM_COUNCIL_WEBHOOK_ALLOWED_HOSTS`

### Network Security

- `llm-council serve` listens on `127.0.0.1` by default. Pass `--host 0.0.0.0` only when other machines need to reach it, and set `LLM_COUNCIL_API_TOKEN` when you do
- A server with no `LLM_COUNCIL_API_TOKEN` accepts council requests only when the `Host` header is listed in `LLM_COUNCIL_SERVE_ALLOWED_HOSTS`, or is `localhost`/loopback on a connection that itself comes from a loopback address, and refuses requests a browser makes on behalf of another website (`Sec-Fetch-Site: cross-site`, `same-site` on an allowlisted name, or an `Origin` that is not loopback, an allowed host, or listed in `LLM_COUNCIL_SERVE_ALLOWED_ORIGINS`). This stops a web page you visit from spending your key and stops DNS rebinding. A program on another machine that forges `Host: localhost` is refused, because its connection is not loopback. This is still not authentication: a non-browser client that sends an allowlisted `Host` is served, and so is anyone reaching the server through a proxy on the same machine that rewrites `Host` to a loopback name without passing `X-Forwarded-For`. A reachable server needs the token. The cross-site check relies on the `Sec-Fetch-Site` header, which browsers send only to `https` and `localhost` addresses (Chrome 76, Firefox 90, Safari 16.4 and later): a tokenless server allowlisted under a plain-`http` name or LAN address is still exposed to a cross-site `GET` from a page its users visit. Use the token there
- `serve` puts no limit on prompt length, model count or runs in progress unless you set `LLM_COUNCIL_SERVE_MAX_PROMPT_CHARS`, `LLM_COUNCIL_SERVE_MAX_MODELS` and `LLM_COUNCIL_SERVE_MAX_CONCURRENT`. Set them when other people can use the server; anyone allowed to call it spends the server's key
- Send a caller's own OpenRouter key in the `X-OpenRouter-API-Key` header or a POST body, never in the URL. The server masks `api_key=` in its own access log, but a proxy in front of it logs the URL as it arrives

- Use HTTPS for all external communications
- Configure webhook HTTPS enforcement: `LLM_COUNCIL_WEBHOOK_HTTPS_ONLY=true`
- Review gateway configurations for sensitive data exposure

## Known Security Considerations

### `verify()` / `council-gate` is not a defense against malicious pull requests

**This is a design non-goal, not a gap to be fixed** (see
[ADR-053](docs/adr/ADR-053-verify-file-selection-trust-boundary.md),
"Threat model and non-goals").

`verify()` reads the contents of the files under review into an LLM prompt. An
adversary who can commit code into the reviewed diff also controls those bytes,
and can therefore attempt prompt injection against the reviewing models. No
file-selection policy can prevent this. Any carve-out in the selection rules
becomes the next bypass — the attacker writes the bytes.

Accordingly:

- **Do not use `council-gate` as a security control against hostile
  contributions.** Use branch protection, `CODEOWNERS`, required human review,
  and supply-chain scanning for that.
- `verify()` is a **review aid**. Its coverage receipt tells you honestly which
  files it read; it makes no claim that an adversary could not have influenced
  the verdict.

What ADR-053 *does* guarantee: a file whose path matches the compiled-in list of
credential file names is never transmitted, and coverage is honest (a `pass` is
never returned over a file the council did not read).

The list is matched on the file's **name and directory**, not its content. It
covers the standard names credential tools use (`.env` and `*.env`, registry
configs, cloud key files, SSH and other private keys, Terraform variables and
state, and similar). It cannot recognise a secret in a file with an ordinary
name, and it deliberately leaves out names that usually hold no secret, such as
`gradle.properties`, `database.yml`, `nuget.config` and `auth.json`. Keep secrets out of git;
the list is a backstop for accidents, not a scanner.

### Verification reads only committed content

Files under review are read exclusively from git object storage
(`git cat-file` / `git show <sha>:<path>`). Untracked and `.gitignore`d files —
including a typical local `.env` — are never read and never transmitted.

### Git is started by absolute path

`verify` and `gate` run inside the repository under review, so they must not let
that repository choose which program starts. Git is located once on `PATH` and
launched by its absolute path; empty and relative `PATH` entries are ignored, and
a missing git is an error, never a fallback to the bare name `git`
(GHSA-v5x5-4w8j-gwvq: before 0.56.2, on Windows, a `git.exe` in the reviewed
directory was run instead of the real git). This protects the launch of git
only. Reviewing a repository you do not trust still means its content reaches
the models (see the non-goal above), and git itself reads that repository's
configuration.

### What is sent to third-party LLM providers

Running `verify` transmits the **contents of the files under review** to your
configured provider(s) (OpenRouter, Anthropic, OpenAI, …). Treat the reviewed
snapshot as disclosed to that provider under its data-retention terms. Credential
files are excluded by a compiled-in, non-overridable denylist that a repository
cannot re-admit.

### Prompt Injection

The council uses XML sandboxing in Stage 2 to prevent prompt injection attacks during peer review. However, users should still:

- Sanitize user inputs before sending to the council
- Review synthesized outputs before automated actions
- Use binary verdict mode for security-critical decisions
- **Never** treat a `verify` verdict as an authorization decision over
  attacker-controlled content (see the non-goal above)

### Data Privacy

- Session data is stored locally by default
- Cross-session bias metrics require explicit consent
- Query hashing (for RESEARCH consent) uses HMAC with configurable secret

## Automated Security Scanning

LLM Council implements a multi-layered security scanning pipeline (see [ADR-035](docs/adr/ADR-035-devsecops-implementation.md)):

### Pre-commit Hooks (Layer 1)
- **Gitleaks**: Secret detection before commit
- **Ruff**: Python linting and formatting

### CI/CD Security Checks (Layer 2)
- **CodeQL**: Semantic code analysis for Python vulnerabilities
- **Semgrep**: SAST with custom LLM-specific rules
- **Dependency Review**: License and vulnerability checking on PRs

### Post-Merge Security (Layer 3)
- **Snyk**: Continuous dependency monitoring
- **Trivy**: Container and filesystem vulnerability scanning
- **SonarCloud**: Code quality and security analysis

### Release Security (Layer 4)
- **SBOM**: CycloneDX Software Bill of Materials attached to releases
- **SLSA Provenance**: Level 3 build provenance attestations (Sigstore-signed)
- **OpenSSF Scorecard**: Automated security health metrics ([view score](https://scorecard.dev/viewer/?uri=github.com/amiable-dev/llm-council))
- **PyPI Attestations**: Automatic attestations via Trusted Publisher
- Enables downstream vulnerability tracking and artifact verification

### Installing Pre-commit Hooks

```bash
pip install pre-commit
pre-commit install
```

## Security Updates

Security updates are released as patch versions. Subscribe to:

- [GitHub Releases](https://github.com/amiable-dev/llm-council/releases) (Watch > Custom > Releases)
- [Security Advisories](https://github.com/amiable-dev/llm-council/security/advisories)

## Acknowledgments

We thank the security researchers who have helped improve the security of LLM Council:

- (Your name could be here!)
