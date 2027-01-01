# Gate JSON result

`llm-council gate --output-format json` prints one JSON document on stdout. It is the [verify response](../guides/verify.md) plus one object, `gate`. This page is the contract for that object ([ADR-057](../adr/ADR-057-council-gate-required-ci-lane.md)).

Available from llm-council-core 1.2.0. The JSON Schema ships in the package as `llm_council/verification/gate_result.schema.json`; load it with `llm_council.verification.gate_contract.load_schema()`.

## What to read

Read `gate.outcome`. Do not branch on the exit code alone: exit code 2 covers both "the council reviewed and is unsure" and "the council did not run".

| `gate.outcome` | Meaning | Exit code |
|---|---|---|
| `pass` | The council reviewed the subject and passed it. | 0 |
| `fail` | The council reviewed the subject and failed it. | 1 |
| `inconclusive` | The council reviewed, and the result does not stand as a pass. `gate.outcome_reason` is `low_confidence` or `incomplete_coverage`. | 2 |
| `not_run` | The review did not happen or did not complete. `gate.outcome_reason` says why. | 2, or 3 when nothing was reviewable |
| `not_applicable` | Never printed by `gate`. Written by llm-council-action v2 for a draft PR or a PR with no matching paths. | n/a |

llm-council-action v2 writes documents in this schema too: `not_applicable` (`draft`, `no_matching_paths`), and `not_run` for reasons of its own, such as `subject_mismatch` when the result is not about the pull request's head. Its README lists them. Treat a reason you do not know as its outcome says. To use the result as a required check, see [The gate as a required check](../guides/gate-required-check.md).

`outcome` is computed from the result in this order. The first match wins:

1. the gate itself failed (`invalid_snapshot`, `invalid_base`, `coverage_policy_refused`, `dependency_missing`, `gate_exception`): `not_run`;
2. the result has an `error` marker (`no_reviewable_content`, `input_too_large`, ...): `not_run`, whatever `verdict` says;
3. `verdict` is `pass`: `pass`;
4. `verdict` is `fail`: `fail`;
5. `verdict` is `unclear` and `unclear_reason` is `low_confidence` or `incomplete_coverage`: `inconclusive`;
6. anything else: `not_run`.

Rule 6 fails closed. It covers `infra_failure`, `output_truncated`, `timeout`, `chairman_disabled`, a missing reason, and any value a later release adds.

## Fields

| Field | Type | Meaning |
|---|---|---|
| `gate.schema_version` | integer | `1`. Raised only when a field on this page changes in a breaking way. It is separate from the package version. New fields do not raise it, so ignore fields you do not know. |
| `gate.core_version` | string | The installed `llm-council-core` version. |
| `gate.outcome` | string | See above. |
| `gate.outcome_reason` | string or null | The `unclear_reason`, the `error` marker, or a gate-level code. `null` for `pass` and `fail`. |
| `gate.exit_code` | integer | The code the `gate` process exits with, derived from `outcome`: 0 only for `pass`, 1 for `fail`, 3 when nothing was reviewable, otherwise 2. Trust this one: the top-level `exit_code` is the verify result's own and says 2 where `gate` exits 3. |
| `gate.reviewed_sha` | string or null | The full SHA that `--snapshot` resolved to, and the commit the council was given. `null` when it did not resolve; the outcome is then `not_run`. |
| `gate.base_sha` | string or null | The commit the changed set was computed against. With `--base`, the merge base of that commit and the snapshot. Without it, the first parent of the reviewed commit. `null` when `--file-paths` named the subject and no `--base` was given. |
| `gate.head_sha` | string or null | The PR head, when the reviewed commit is a pull request's merge commit: the second parent of a commit with exactly two parents. With `--base` it is `null` when the base already contains that parent, which is the case when the reviewed commit is a PR head that merged the base branch in (#845). Without `--base` the second parent is reported as it is. **To check that a result is for the commit you asked about, compare `reviewed_sha`, which is always the snapshot you passed.** Set even when `--file-paths` leaves `base_sha` null. |
| `gate.ignore_source` | string or null | The commit the `.llmignore` file was read from. This is `base_sha` when there is one, so a change cannot write the ignore rules it is reviewed under. Otherwise it is the reviewed commit. |
| `gate.tier` | string | The tier that ran. |
| `gate.coverage_status` | string | `complete`: nothing was omitted. `acknowledged`: every omission has a reason in `LLM_COUNCIL_COVERAGE_ACK_REASONS`. `incomplete`: an omission would clamp a pass (a path you named, or a reason that is not acknowledged). `unknown`: the result has no coverage receipt. Computed whatever the verdict. |
| `gate.files` | object or null | How much of the subject the council read (#838; absent from documents written by core 1.6.0 and earlier). Six non-negative integers and a boolean: `total` (`reviewed` + `omitted`), `reviewed`, `reviewed_in_full`, `reviewed_in_part` (a file cut to fit the input; it counts in `reviewed`), `omitted` (every file left out, for any reason), `did_not_fit` (the part of `omitted` with reason `too_large`), and `list_capped` (`true` when directory expansion reached its file limit and left files out; from the release with #865 each of them is counted in `omitted`, so `total` is exact. In 1.6.x and earlier they were counted nowhere and the flag was also set when the list was exactly the limit long). `null` when the run produced no coverage receipt: a count that was not made is not zero. It describes; `outcome` does not depend on it. |

Two fields outside `gate` matter to a gate consumer:

- `diagnostics.verdict_source` says which verdict path ran. `mechanical` means the verdict is a function of the structured findings. `legacy` means it was read from the chairman's prose, and `--confidence-threshold` can turn a `pass` into `unclear` there. Structured findings being on does not guarantee `mechanical`: a run whose findings do not parse falls back to `legacy`.
- `diagnostics.inner_verdict` is telemetry. Do not use it to decide.

## Which commit was reviewed

On a pull request, CI checks out a merge commit. `gate` reviews the difference between that commit and its first parent, which is the whole pull request. So for a PR run:

- `reviewed_sha` is the merge commit,
- `base_sha` is the tip of the base branch at that time,
- `head_sha` is the PR's head commit.

Key your records on `head_sha` together with `base_sha`.

If you pass a PR's head commit as `--snapshot` on its own, only that one commit's changes are reviewed. To review the whole pull request at its head commit, add `--base`:

```bash
llm-council gate --snapshot "$HEAD_SHA" --base "$BASE_SHA" --output-format json
```

The changed set is then everything between the merge base of the two commits and the snapshot. `reviewed_sha` is the head commit, `base_sha` is the merge base, and `head_sha` is `null` because the reviewed commit is not a merge.

If `--base` does not resolve, or shares no history with the snapshot, the outcome is `not_run` with reason `invalid_base`. The gate does not fall back to another base. In CI this usually means a shallow clone: fetch full history.

## The ignore file

`gate` reads `.llmignore` (and the other ignore files it recognises) from `base_sha`, not from the commit under review. A pull request that adds an ignore line for a file it changes does not hide that file from its own review. The changed ignore file is reviewed like any other changed file, and the new rule applies once it is merged.

Without `--base`, the base is the reviewed commit's first parent. For the merge commit a CI platform builds for a pull request, that is the base branch. For a commit someone else authored, the first parent is whatever they made it, so pass `--base` from a value the author does not control, such as the pull request event's base SHA.

A `--snapshot` that does not resolve to a commit stops the gate with reason `invalid_snapshot`.

Two cases still read the ignore file from the reviewed commit: `--file-paths` without `--base`, and a root commit, which has no base. `verify` through MCP and HTTP is unchanged.

## When there is no document

Every exit after the arguments parse prints one document. An argument error (for example a missing `--snapshot`) exits 2 with usage on stderr and nothing on stdout. Treat empty or unparseable stdout as `not_run`.

Diagnostics go to stderr. Capture stdout alone.

When the gate itself fails, the document has no verify fields beyond `verdict`, `exit_code`, `error` and `rationale`, and the exception text is on stderr only.

## Examples

A pass on a pull request (verify fields shortened):

```json
{
  "verification_id": "57948539",
  "verdict": "pass",
  "exit_code": 0,
  "unclear_reason": null,
  "diagnostics": {"verdict_source": "mechanical", "findings_by_severity": {"minor": 2}},
  "gate": {
    "schema_version": 1,
    "core_version": "1.2.0",
    "outcome": "pass",
    "outcome_reason": null,
    "exit_code": 0,
    "reviewed_sha": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    "base_sha": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
    "head_sha": "cccccccccccccccccccccccccccccccccccccccc",
    "ignore_source": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
    "tier": "high",
    "coverage_status": "complete",
    "files": {"total": 3, "reviewed": 3, "reviewed_in_full": 3, "reviewed_in_part": 0, "omitted": 0, "did_not_fit": 0, "list_capped": false}
  }
}
```

Reviewed, but a changed file was not read:

```json
{
  "verification_id": "0c1d2e3f",
  "verdict": "unclear",
  "exit_code": 2,
  "unclear_reason": "incomplete_coverage",
  "gate": {
    "schema_version": 1,
    "core_version": "1.2.0",
    "outcome": "inconclusive",
    "outcome_reason": "incomplete_coverage",
    "exit_code": 2,
    "reviewed_sha": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    "base_sha": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
    "head_sha": "cccccccccccccccccccccccccccccccccccccccc",
    "ignore_source": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
    "tier": "high",
    "coverage_status": "incomplete",
    "files": {"total": 4, "reviewed": 3, "reviewed_in_full": 3, "reviewed_in_part": 0, "omitted": 1, "did_not_fit": 0, "list_capped": false}
  }
}
```

The chairman call failed:

```json
{
  "verification_id": "9a8b7c6d",
  "verdict": "unclear",
  "exit_code": 2,
  "unclear_reason": "infra_failure",
  "gate": {
    "schema_version": 1,
    "core_version": "1.2.0",
    "outcome": "not_run",
    "outcome_reason": "infra_failure",
    "exit_code": 2,
    "reviewed_sha": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    "base_sha": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
    "head_sha": "cccccccccccccccccccccccccccccccccccccccc",
    "ignore_source": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
    "tier": "high",
    "coverage_status": "complete"
  }
}
```

The gate failed before the council ran:

```json
{
  "verdict": "unclear",
  "exit_code": 2,
  "error": "gate_exception",
  "rationale": "The gate raised RuntimeError before a result was produced. The council's result is unknown; see the gate's stderr.",
  "gate": {
    "schema_version": 1,
    "core_version": "1.2.0",
    "outcome": "not_run",
    "outcome_reason": "gate_exception",
    "exit_code": 2,
    "reviewed_sha": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    "base_sha": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
    "head_sha": null,
    "ignore_source": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
    "tier": "balanced",
    "coverage_status": "unknown",
    "files": null
  }
}
```

## Which reviewers answered

Outside the `gate` object, `input_metrics.reviewers_responded` is how many reviewers answered, and `input_metrics.reviewer_outcomes` names each model and how its call ended (`ok`, `timeout`, `payment_required` and so on) for each stage. A reader that wants more than "at least one reviewer" should compare `reviewers_responded` with its own minimum; the `stage1` rows say why the others are missing. Only `ok` is an answer: `empty` is a call that returned no text, and `truncated` is one whose text stopped at the output limit. The classes are listed in the [verify guide](../guides/verify.md#reviewer-outcomes). Both fields are additive; `schema_version` is still 1.

## Reading `files` (#838)

`coverage_status: "acknowledged"` says every unread file had an accepted reason. It does not say how many there were. `too_large` is an accepted reason by default, so a `pass` can stand over one file of eleven:

```json
"coverage_status": "acknowledged",
"files": {"total": 11, "reviewed": 1, "reviewed_in_full": 1, "reviewed_in_part": 0, "omitted": 10, "did_not_fit": 10, "list_capped": false}
```

A consumer that wants a stricter rule than the default can apply one from these numbers, for example treating `did_not_fit > 0`, `reviewed_in_part > 0` or `list_capped` as not reviewed. `gate` itself does not: its `outcome` and exit code are unchanged by this field.
