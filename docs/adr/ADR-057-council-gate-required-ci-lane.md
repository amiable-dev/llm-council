# ADR-057: The Council Gate as a Consumer-Requirable CI Lane

**Status:** Proposed 2026-12-21 — **rev 1**. Review requested.
**Decision Makers:** llm-council maintainers
**Proposed by:** the epic-loop consumer. Its ADR-006 (factory controls) makes the Council a required CI lane whose result a readiness script reads, instead of an MCP call that the implementing session makes and reports itself.
**Relates to:** ADR-034 (verify), ADR-047 (UNCLEAR taxonomy), ADR-051 (mechanical verdict), ADR-053 (file selection and coverage), ADR-054 (confidence is telemetry).
**Not re-opened here:** ADR-052 / [#500](https://github.com/amiable-dev/llm-council/issues/500) (structured-findings default), ADR-055 / [#598](https://github.com/amiable-dev/llm-council/issues/598) (chairman resilience), [#767](https://github.com/amiable-dev/llm-council/issues/767) (completeness weight), [#768](https://github.com/amiable-dev/llm-council/issues/768) (fuser spike). This ADR depends on none of them.
**Repos touched:** `llm-council` (the `gate` CLI contract, docs, workflows) and `llm-council-action`.

**Review history:**

- **rev 1** — the consumer's draft, corrected against `origin/master` at `71380c9` (v1.1.0) and `llm-council-action` at `a41c815`. The draft's facts F1–F5 held. F6 is answered (no ADR-054 contradiction on the mechanical path). F7 and F8 were incomplete in ways that change the decisions. Five facts were added (F9–F13). The largest change to the decisions: the draft told consumers to pass the PR head SHA as the subject, which would review only the last commit of the PR.

## Context

### Concepts this ADR adopts

From the consumer's research sweep:

- **One readiness verdict:** "every expected lane ran and every lane passed" (Kiro Crew). A lane's result must be machine-readable and tied to a commit.
- **A PR never writes its own judge** (Kiro Crew). The review record must come from somewhere the implementer does not control.
- **Computational over inferential sensors** (Böckeler). A consumer should branch on fields, not parse prose.
- **Grade outcomes; keep graders versioned** (Anthropic, agent evals).

### Facts

Read on `origin/master` at `71380c9` and `llm-council-action` at `a41c815`.

| # | Fact | Where |
|---|---|---|
| F1 | `gate` has `--tier` (`quick`, `balanced`, `high`, `reasoning`; default `balanced`) and `--output-format json`. | `cli.py`, gate parser |
| F2 | The action passes neither. It runs text mode with stderr merged into stdout, maps the exit code to a verdict, and greps the text for `confidence`. | `action.yml` |
| F3 | The action's outputs are `verdict`, `exit-code`, `confidence`, `summary`, `transcript-path`. | `action.yml` |
| F4 | Action defaults: `confidence-threshold: 0.8`, `fail-on-unclear: false`, `version: 0.56.1`. Core is 1.1.0. | `action.yml` |
| F5 | `LLM_COUNCIL_STRUCTURED_FINDINGS` is off by default and the action does not set it. ADR-052's separate mode variable is not implemented, so there is no shadow mode today. | `verification/findings.py` |
| F6 | **The threshold cannot change a mechanical verdict.** When `diagnostics.verdict_source == "mechanical"`, the verdict is `policy(findings)`; the earlier threshold softening is overwritten. Pinned by `test_mechanical_verdict.py::test_confidence_never_softens_the_mechanical_verdict` (threshold 0.99, verdict `pass`). **The threshold still gates whenever `verdict_source == "legacy"`**: the flag is off, the findings did not parse (`findings_source == "fallback"`), or the findings parser raised. So turning structured findings on does not make the threshold inert on every run. `unclear_reason == "low_confidence"` is reachable only on the legacy path. | `verification/verdict_extractor.py` |
| F7 | The action's default subject is `github.sha`, the `refs/pull/N/merge` commit on `pull_request`. With no `--file-paths`, discovery diffs `<sha>^1 <sha>`. For the merge commit that is exactly the PR's changes (#704). **For a PR head SHA it is only the last commit's changes.** | `verification/file_ops.py`, `council-gate.yml` |
| F8 | llm-council's own gate workflow has three different non-run outcomes. A draft PR skips the job by a job-level `if`; a skipped job satisfies a required check. A `paths:` filter means the workflow does not run; a required check then waits for ever. A missing key leaves the job green with a warning. | `.github/workflows/council-gate.yml` |
| F9 | The gate JSON is the `run_verification` result dict. It has no `schema_version`, no core version and no reviewed SHA. There is no single coverage status field; the receipt is `coverage.{reviewed, omitted, clamped, policy, explicit_omitted}`. | `verification/pipeline.py`, `schemas.py` |
| F10 | Some `gate` exits print no JSON in JSON mode: the `LLM_COUNCIL_COVERAGE_POLICY=warn` refusal, the two import-error paths, and the blanket `except`. All three return 2, the same code as a deliberated `unclear`. | `cli.py`, `run_gate` |
| F11 | Results where the council did not run carry an `error` marker and `unclear_reason: null`: `no_reviewable_content` (exit 3), `input_too_large` (exit 2). `chairman_disabled` is an `unclear_reason` with no deliberated verdict. | `verification/api.py`, `verdict_extractor.py` |
| F12 | The ignore file (`.llmignore` family) is read from the reviewed snapshot, and `ignored` is in the default coverage acknowledgement set. A PR can add an ignore line for a file it changes and still receive `pass`. | `verification/git_queries.py`, `coverage.py` |
| F13 | The sync job that updates the action's default `version` has failed on every release since v0.56.2 with `Bad credentials` (`ACTION_REPO_PAT`). The same job force-moves the action's `v1` tag and writes core-version tags (`v0.56.1`) into the action repo, next to the action's own `v1.0.0`. llm-council's workflow pins the action at `214ec36`, the v0.45.0 sync commit. | `.github/workflows/sync-action.yml`, run history |

## Decision

### D1: `gate --output-format json` is a declared, versioned contract

In JSON mode, `gate` prints exactly one JSON document to stdout on every exit path. Diagnostics go to stderr.

The document is the existing verify result plus one new top-level object, `gate`. Nothing existing is renamed or removed, so this is additive and ships in a core minor.

| Field | Meaning |
|---|---|
| `gate.schema_version` | Integer, starts at `1`. Raised only for a breaking change to a documented field. |
| `gate.core_version` | The installed `llm-council-core` version. |
| `gate.outcome` | `pass`, `fail`, `inconclusive` or `not_run`. See the table below. |
| `gate.outcome_reason` | The `unclear_reason`, the `error` marker, or a gate-level code (`coverage_policy_refused`, `dependency_missing`, `gate_exception`). `null` for `pass` and `fail`. |
| `gate.reviewed_sha` | The full 40-character SHA that `--snapshot` resolved to. |
| `gate.base_sha` | The commit the changed set was computed against. `null` when `--file-paths` named the subject. |
| `gate.head_sha` | The second parent, when the reviewed commit is a merge. For `refs/pull/N/merge` this is the PR head. Otherwise `null`. |
| `gate.tier` | The tier that ran. |
| `gate.coverage_status` | `complete` (nothing omitted), `acknowledged` (every omission has an acknowledged reason), `incomplete` (at least one omission clamped, or would have), or `unknown` (no receipt). |

`gate.outcome` is a pure function of fields that already exist:

| Result | `outcome` |
|---|---|
| `verdict == "pass"` | `pass` |
| `verdict == "fail"` | `fail` |
| `unclear` with reason `low_confidence` or `incomplete_coverage` | `inconclusive`: the council reviewed and the result does not stand as a pass |
| `unclear` with reason `infra_failure`, `timeout` or `chairman_disabled` | `not_run`: the review did not complete |
| any `error` marker (F11) or gate-level failure (F10) | `not_run` |

Exit codes do not change: 0, 1, 2, and 3 for `no_reviewable_content`.

The contract is a JSON Schema file in the repo, a reference page at `docs/reference/gate-json.md`, and a contract test that runs every exit path of `run_gate` and validates stdout against the schema. `verdict_source` stays where it is, at `diagnostics.verdict_source`, and is named in the reference page as the field that tells a consumer which verdict path ran (F6).

`diagnostics.inner_verdict` stays telemetry. It is in the document, and the reference page repeats the existing rule: it is not control flow.

### D2: The subject of a PR review

**The recipe reviews the merge commit, and the result names both commits.** `reviewed_sha` is what the council read. `head_sha` is the PR head. A consumer that keys records on the head SHA reads `head_sha`, and treats a result as current only while `base_sha` is still the base it expects.

**`gate` gains `--base <sha>`.** With it, the changed set is `merge-base(base, snapshot)..snapshot`, so a consumer can review a head commit directly and get the whole PR. Without it, behaviour is unchanged.

**With `--base`, the ignore file is read from the base, not from the snapshot** (F12). The judge's configuration then comes from a commit the PR does not write. A PR that changes the ignore file still has that file reviewed as an ordinary changed file.

The action refuses a `pull_request` run whose `snapshot` is neither a merge commit nor accompanied by `base`, because that run would review one commit and report it as the PR.

### D3: The threshold is a legacy-path input

There is no bug to fix in core: F6 shows ADR-054 holds on the mechanical path.

In the action, `confidence-threshold` loses its `0.8` default. When unset, the action does not pass the flag and core's `0.7` applies. The input's description says it affects only runs where `verdict_source` is `legacy`. The step summary shows a threshold only on those runs.

Removing the legacy softening from core is a breaking change and is not decided here. It belongs with the other 2.0 changes.

### D4: Action v2

**Outputs**, all read from the JSON, none from grep:

`result-path`, `outcome`, `outcome-reason`, `verdict`, `unclear-reason`, `verdict-source`, `findings-critical`, `findings-major`, `findings-minor`, `coverage-status`, `verification-id`, `reviewed-sha`, `head-sha`, `base-sha`, `core-version`, `schema-version`. `confidence` remains, described as telemetry. `exit-code`, `summary` and `transcript-path` remain.

Findings counts are empty strings, not `0`, when `verdict-source` is not `mechanical`. Unknown is not zero.

**Inputs:**

- `tier`, passed to `--tier`.
- `base`, passed to `--base`.
- `structured-findings`, default `true`. It sets `LLM_COUNCIL_STRUCTURED_FINDINGS` for the step. This is an action-level default for a CI gate. It does not change the core default.
- `unclear-policy`: `fail` (default) or `pass`. It applies to `inconclusive` only.
- `upload-result`, default `true`: uploads the JSON as an artifact named `council-gate-<head or reviewed sha>`, which is how a reader outside the workflow gets the result.

**`not_run` always fails the step, with its own error annotation.** No input makes a review that did not happen show green. `fail-on-unclear` is kept as a deprecated alias for `unclear-policy` and gets the same rule.

The action captures stdout alone as the result file. It passes inputs to the shell through `env`, not by interpolating `${{ inputs.* }}` into the script.

These are behaviour changes for existing users, so they ship as the action's v2. v1 keeps its behaviour.

### D5: A recipe for a required check

Documented in `docs/guides/`, and applied to llm-council's own `council-gate.yml`:

- The required job always runs. No workflow-level `paths:` and no job-level `if`.
- The `pull_request` trigger includes `ready_for_review`, so a PR that leaves draft gets a review.
- A draft PR, and a PR that changes no reviewable path, end green with a result file whose outcome says so (`not_applicable`, reason `draft` or `no_matching_paths`). These two are written by the recipe's own step, not by `gate`.
- A missing key fails. This includes fork PRs, which receive no secrets, and Dependabot PRs unless the key is also a Dependabot secret. The recipe does not use `pull_request_target`. A maintainer who has looked at a fork PR can run the gate through `workflow_dispatch` with the PR's SHAs.
- A readiness reader requires `outcome == "pass"` for the head SHA it is about to merge, or `not_applicable` with a reason it accepts. It does not read the colour of the check.
- A branch-protection required check runs the workflow file from the PR, so the PR can edit it. Where repository rulesets with required workflows are available, the recipe uses them, because they run the workflow from a ref the PR does not control. Where they are not, the reader checks that the workflow file is unchanged in the PR.

### D6: The action's version pin and tags

- The action has its own semantic version. The sync job stops writing core-version tags into the action repo.
- The sync job moves the major tag that matches the action's current major, read from the action repo, not a hardcoded `v1`.
- A scheduled check in the action repo fails when the default `version` is more than one core minor behind PyPI. A failed sync is then visible within a day and not at the next incident.
- The release checklist in `CLAUDE.md` gains a step: confirm the sync run succeeded.

The expired `ACTION_REPO_PAT` is a secret rotation for the maintainer.

## Not adopted

The consumer's three open questions, decided:

1. **A prior `verification_id` as input to a re-review: no.** A reviewer shown the last round's findings tends to confirm them, and independence between rounds is what a second review is for. The evidence channel (ADR-042) remains the way to supply context, and the caller chooses what goes in.
2. **Consumer eval-sets run by `bench`: no.** `bench` measures the council against a governed dataset (ADR-048). A consumer's cases belong to the consumer. D1 is what makes a consumer-side runner stable.
3. **Waiting for ADR-052 Stage B: no.** There is no shadow mode to wait for (F5). The action sets a flag that exists today, for callers who chose a CI gate. When ADR-052's mode variable ships, `structured-findings: true` maps to `active`.

Also not adopted: exposing `inner-verdict` as a named action output. It is in the result file. A named output invites the bypass that `VerifyDiagnostics` warns against.

## Consequences

- A consumer can require the Council lane and read its result by field, per commit.
- The gate JSON becomes a compatibility surface. Changes to documented fields need a `schema_version` bump.
- Action v2 turns some green runs red: an `unclear` that was a warning, and any run where the council did not run. That is the intent, and the reason for a major version.
- `--base` adds a second way to choose the changed set. The merge-commit route stays the default.
- Fork PRs cannot satisfy a required Council lane without a maintainer. That cost is accepted. The alternative is to run with secrets on untrusted code.
- The fallback case remains: with structured findings on, a run whose findings do not parse is a legacy run, threshold included. A consumer that wants only mechanical verdicts checks `verdict-source`.

## Work items (indicative)

Core, one minor release:

- T1 `gate` JSON: the `gate` object, JSON on every exit path, schema file, contract test, reference page.
- T2 `gate --base`, including the ignore file read from the base.
- T3 Recipe guide. Apply it to `council-gate.yml`.
- T4 Sync job: major tag from the action repo, no core-version tags. Release checklist step.

Action, v2:

- T5 JSON-driven outputs and step summary; `tier`, `base`, `structured-findings`, `unclear-policy`, `upload-result`; `not_run` always fails; inputs through `env`.
- T6 Scheduled pin check.
- T7 Release notes and migration from v1.

For the maintainer: rotate `ACTION_REPO_PAT`; publish action v2.
