# ADR-057: The Council Gate as a Consumer-Requirable CI Lane

**Status:** Accepted 2026-12-21 (maintainer) — rev 2. The D2 ignore-file change is approved for a minor release under the security exception.
**Decision Makers:** llm-council maintainers
**Proposed by:** the epic-loop consumer. Its ADR-006 (factory controls) makes the Council a required CI lane whose result a readiness script reads, instead of an MCP call that the implementing session makes and reports itself.
**Relates to:** ADR-034 (verify), ADR-047 (UNCLEAR taxonomy), ADR-051 (mechanical verdict), ADR-053 (file selection and coverage), ADR-054 (confidence is telemetry).
**Not re-opened here:** ADR-052 / [#500](https://github.com/amiable-dev/llm-council/issues/500) (structured-findings default), ADR-055 / [#598](https://github.com/amiable-dev/llm-council/issues/598) (chairman resilience), [#767](https://github.com/amiable-dev/llm-council/issues/767) (completeness weight), [#768](https://github.com/amiable-dev/llm-council/issues/768) (fuser spike). This ADR depends on none of them.
**Repos touched:** `llm-council` (the `gate` CLI contract, docs, workflows) and `llm-council-action`.

**Review history:**

- **rev 2** — council review of rev 1 (`verify`, tier=high, structured findings, snapshot `c90e47a5`, **fail**, 3 critical / 7 major / 4 minor / 1 info, `verdict_source=mechanical`, `verification_id` `57948539`). Accuracy scored 10.0/10; the rejection was on completeness. All three criticals accepted. (1) Rev 1 read the ignore file from the base only when `--base` was given, so the recipe's own default path, the merge commit, kept the hole F12 describes. D2 now reads it from the base on every path that has one. (2) Rev 1's recipe wrote `not_applicable` records that D1's schema did not define. `not_applicable` is now a fifth outcome in the one schema, written by the action. (3) Rev 1 offered `workflow_dispatch` as the route for fork PRs. A dispatched run does not attach a check to the PR commit, so it cannot satisfy a required check. D5 now says so and gives the route that works. All seven majors accepted: outcome precedence, the scope of "every exit path", validation of `--base`, the reader's provenance checks, a deterministic `coverage_status`, the `fail-on-unclear` mapping, and validation of `head_sha` against the PR. Minors accepted: the pin rule is defined, the 0.8 to 0.7 threshold change is named as a migration item, and `upload-result` now defaults to off with its data handling stated. The request for example documents is a T1 deliverable, not ADR text.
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

The document is the existing verify result plus one new top-level object, `gate`. Nothing existing is renamed or removed, and text mode does not change, so this is additive and ships in a core minor. `gate.schema_version` versions the JSON document. It is separate from the package version: a core major does not by itself raise it, and a core minor never breaks it.

| Field | Meaning |
|---|---|
| `gate.schema_version` | Integer, starts at `1`. Raised only for a breaking change to a documented field. |
| `gate.core_version` | The installed `llm-council-core` version. |
| `gate.outcome` | `pass`, `fail`, `inconclusive`, `not_run` or `not_applicable`. See the table below. |
| `gate.outcome_reason` | The `unclear_reason`, the `error` marker, or a gate-level code (`coverage_policy_refused`, `dependency_missing`, `invalid_base`, `gate_exception`). `null` for `pass` and `fail`. |
| `gate.reviewed_sha` | The full 40-character SHA that `--snapshot` resolved to. `null` when the gate failed before it resolved one. |
| `gate.base_sha` | The commit the changed set was computed against. `null` when `--file-paths` named the subject. |
| `gate.head_sha` | The second parent, when the reviewed commit has exactly two parents. For `refs/pull/N/merge` this is the PR head. Otherwise `null`. Core reports the topology and does not know the PR; the action checks it (D4). |
| `gate.ignore_source` | The commit the ignore file was read from (D2). |
| `gate.tier` | The tier that ran. |
| `gate.coverage_status` | `complete`, `acknowledged`, `incomplete` or `unknown`. Derivation below. |

`gate.outcome` is a pure function of fields that already exist. The rows are tried in order and the first match wins:

| # | Result | `outcome` |
|---|---|---|
| 1 | a gate-level failure (F10) | `not_run` |
| 2 | any `error` marker (F11), whatever the verdict says | `not_run` |
| 3 | `verdict == "pass"` | `pass` |
| 4 | `verdict == "fail"` | `fail` |
| 5 | `unclear` with reason `low_confidence` or `incomplete_coverage` | `inconclusive`: the council reviewed and the result does not stand as a pass |
| 6 | anything else | `not_run` |

Row 6 is the fail-closed rule. It covers `infra_failure`, `timeout`, `chairman_disabled`, a missing reason, and any reason or verdict a later release adds. A new value is `not_run` until a schema version says otherwise.

`not_applicable` is never produced by `gate`. The action writes it (D4), in this same schema.

`gate.coverage_status` is computed from the coverage receipt by the function the clamp already uses (`clamping_omissions`), whatever the verdict:

1. no receipt: `unknown`;
2. `clamping_omissions` returns anything (an explicit-origin omission, or a reason outside the acknowledged set): `incomplete`;
3. `omitted` is non-empty: `acknowledged`;
4. otherwise `complete`.

**Scope of "every exit path".** It means every path after the arguments parse. An argument error still exits 2 with usage on stderr and nothing on stdout. A consumer treats empty or unparseable stdout as `not_run`; the action does this and reports reason `no_result`. On a gate-level failure the document has the `gate` object and an `error` marker; `gate` fields that are not known yet are `null`. The schema says which fields each outcome requires.

Exit codes do not change: 0, 1, 2, and 3 for `no_reviewable_content`.

The contract is a JSON Schema file in the repo, a reference page at `docs/reference/gate-json.md`, and contract tests that validate stdout against the schema: one over every exit path of `run_gate`, and one that runs the installed `llm-council gate` as a subprocess, argument errors included. The reference page carries one example document per outcome. `verdict_source` stays where it is, at `diagnostics.verdict_source`, and is named in the reference page as the field that tells a consumer which verdict path ran (F6).

`diagnostics.inner_verdict` stays telemetry. It is in the document, and the reference page repeats the existing rule: it is not control flow.

### D2: The subject of a PR review

**The recipe reviews the merge commit, and the result names both commits.** `reviewed_sha` is what the council read. `head_sha` is the PR head. A consumer that keys records on the head SHA reads `head_sha`, and treats a result as current only while `base_sha` is still the base it expects.

**`gate` gains `--base <sha>`.** With it, the changed set is `merge-base(base, snapshot)..snapshot`, so a consumer can review a head commit directly and get the whole PR. `gate` checks that the base resolves to a commit and shares history with the snapshot. If not, the outcome is `not_run` with reason `invalid_base`; it does not fall back to another base. The recipe takes the base from `github.event.pull_request.base.sha`, which the PR author does not set.

**`gate` reads the ignore file from the base, on every path that computes a changed set** (F12). That is the `--base` commit when given, and otherwise the first parent, which for the merge commit is the base branch. The judge's configuration then comes from a commit the PR does not write, on the default path as well as the `--base` path. `gate.ignore_source` records the commit. A PR that changes the ignore file has that file reviewed as an ordinary changed file, and the change takes effect once merged.

This changes observable behaviour of `gate` in one case: a commit that edits the ignore file is no longer reviewed under its own edit. The old behaviour is the weakness, so it ships in a minor release under the security exception. The maintainer approved this on 2026-12-21. It applies to `gate` only. `verify` through MCP and HTTP is unchanged, and so is `gate --file-paths`, where a named path that is omitted already clamps.

The action refuses a `pull_request` run whose `snapshot` is neither a merge commit nor accompanied by `base`, because that run would review one commit and report it as the PR. On `pull_request` it also compares the result with the event: `head_sha` (or `reviewed_sha` when `base` is used) must equal `github.event.pull_request.head.sha`. A mismatch is `not_run` with reason `subject_mismatch`.

### D3: The threshold is a legacy-path input

There is no bug to fix in core: F6 shows ADR-054 holds on the mechanical path.

In the action, `confidence-threshold` loses its `0.8` default. When unset, the action does not pass the flag and core's `0.7` applies. The input's description says it affects only runs where `verdict_source` is `legacy`. The step summary shows a threshold only on those runs.

Unset is not the same as before: a v1 user who never set the input had 0.8 and gets 0.7 in v2, so some legacy-path runs that were `unclear` become `pass`. The migration notes say this first, and say how to keep 0.8.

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
- `upload-result`, default `false`, with `result-retention-days`: uploads the JSON as an artifact named `council-gate-<head or reviewed sha>`, which is how a reader outside the workflow gets the result. It is off by default because the document contains the findings and the chairman's rationale, which can describe weaknesses in the code. An artifact is readable by anyone who can read the repository, which for a public repository is everyone. The recipe turns it on and says this.
- `paths` (globs) and `skip-draft`, for the recipe (D5). When the PR is a draft and `skip-draft` is set, or when no changed path matches `paths`, the action does not call `gate`. It writes a document in the D1 schema with `gate.outcome: "not_applicable"`, `gate.outcome_reason` `draft` or `no_matching_paths`, the SHAs from the event, and no verify fields, and the step ends green.

**`not_run` always fails the step, with its own error annotation.** No input makes a review that did not happen show green. `fail-on-unclear` is kept as a deprecated alias: `true` means `unclear-policy: fail`, `false` means `pass`, an unset alias means nothing, and `unclear-policy` wins when both are set. Using the alias prints a deprecation warning. Under either name the choice covers `inconclusive` only.

The action captures stdout alone as the result file. It passes inputs to the shell through `env`, not by interpolating `${{ inputs.* }}` into the script.

These are behaviour changes for existing users, so they ship as the action's v2. v1 keeps its behaviour.

### D5: A recipe for a required check

Documented in `docs/guides/`, and applied to llm-council's own `council-gate.yml`:

- The required job always runs. No workflow-level `paths:` and no job-level `if`.
- The `pull_request` trigger includes `ready_for_review`, so a PR that leaves draft gets a review.
- A draft PR, and a PR that changes no reviewable path, end green with a `not_applicable` document written by the action (D4).
- A missing key fails. This includes fork PRs, which receive no secrets, and Dependabot PRs unless the key is also a Dependabot secret. The recipe does not use `pull_request_target`.
- **A fork PR cannot satisfy the required lane.** A `workflow_dispatch` run does not help: its check is not attached to the PR's commit, so branch protection does not see it. The route that works is for a maintainer who has read the PR to push its commits to a branch in the base repository and open the PR from there, which gives an ordinary `pull_request` run with secrets. Otherwise a maintainer merges under whatever bypass the repository's rules give them, and that is a human decision on the record, not a Council pass.
- A readiness reader does not read the colour of the check. It finds the result through the workflow run, not by artifact name alone, and accepts it only when all of these hold: the run belongs to the expected repository and workflow file; the run's event is `pull_request`; it is the latest attempt of the latest run for the PR's current head SHA; the document validates against a `schema_version` the reader knows; `head_sha` is the head it is about to merge and `base_sha` is the base it expects; and `outcome` is `pass`, or `not_applicable` with a reason the reader accepts. Anything else is not ready.
- A branch-protection required check runs the workflow file from the PR, so the PR can edit it. Where repository rulesets with required workflows are available, the recipe uses them, because they run the workflow from a ref the PR does not control. Where they are not, the reader checks that the workflow file is unchanged in the PR.

### D6: The action's version pin and tags

- The action has its own semantic version. The sync job stops writing core-version tags into the action repo.
- The sync job moves the major tag that matches the action's current major, read from the action repo, not a hardcoded `v1`.
- A scheduled check in the action repo compares the default `version` with the latest stable release on PyPI, ignoring pre-releases. It fails when the major differs, or when the major is equal and the minor is more than one behind. A failed sync is then visible within a day and not at the next incident. A new core major is adopted by an action release that states which core majors it supports.
- The release checklist in `CLAUDE.md` gains a step: confirm the sync run succeeded.

`ACTION_REPO_PAT` is rejected by GitHub (expired, revoked or deleted; the log does not say which). Replacing it is for the maintainer.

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
- Action v2 can also turn a legacy-path `unclear` into `pass`, because the default threshold falls from 0.8 to 0.7 (D3).
- `gate` reads the ignore file from the base (D2). A commit that edits the ignore file is reviewed under the old one.
- `--base` adds a second way to choose the changed set. The merge-commit route stays the default.
- Fork PRs cannot satisfy a required Council lane at all; a maintainer has to re-home the branch or use a bypass. That cost is accepted. The alternative is to run with secrets on untrusted code.
- The fallback case remains: with structured findings on, a run whose findings do not parse is a legacy run, threshold included. A consumer that wants only mechanical verdicts checks `verdict-source`.

## Work items (indicative)

Core, one minor release:

- T1 `gate` JSON: the `gate` object, JSON on every exit path, schema file covering all five outcomes, both contract tests, reference page with an example per outcome.
- T2 `gate --base` with validation; the ignore file read from the base on every changed-set path.
- T3 Recipe guide. Apply it to `council-gate.yml`.
- T4 Sync job: major tag from the action repo, no core-version tags. Release checklist step.

Action, v2:

- T5 JSON-driven outputs and step summary; `tier`, `base`, `structured-findings`, `unclear-policy`, `upload-result`, `paths`, `skip-draft`; `not_applicable` documents; the PR subject check; `not_run` always fails; inputs through `env`.
- T6 Scheduled pin check.
- T7 Release notes and migration from v1.

For the maintainer: rotate `ACTION_REPO_PAT`; publish action v2.
