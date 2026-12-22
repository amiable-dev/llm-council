# The gate as a required check

This guide sets up `llm-council gate` as a GitHub check that a pull request must pass before it merges, using [llm-council-action](https://github.com/amiable-dev/llm-council-action) v2. The design is in [ADR-057](../adr/ADR-057-council-gate-required-ci-lane.md). This repository runs the same workflow on itself: see `.github/workflows/council-gate.yml`.

It needs llm-council-core 1.2.0 or later and action v2.

## What you get, and what you do not

The check is green in three cases only:

- the council reviewed the pull request and passed it (`pass`);
- the pull request is a draft, or changes nothing you asked to have reviewed (`not_applicable`);
- you chose `unclear-policy: pass`, and the council reviewed and was unsure (`inconclusive`).

A review that did not happen is `not_run`, and it is always red: no API key, no credit, a timeout, a result the action cannot read. No setting changes that.

Decide these before you make the check required:

- **A pull request from a fork cannot pass.** GitHub gives fork pull requests no secrets, so the council cannot run. See [Fork pull requests](#fork-pull-requests).
- **Dependabot pull requests fail** unless the API key is also a Dependabot secret. See [Dependabot](#dependabot).
- **Every reviewed pull request costs one council run** per push.

## The workflow

```yaml
name: Council gate

on:
  pull_request:
    types: [opened, synchronize, reopened, ready_for_review]

concurrency:
  group: council-gate-${{ github.head_ref || github.ref }}
  cancel-in-progress: true

permissions:
  contents: read
  pull-requests: read   # lets skip-draft confirm the PR is still a draft

jobs:
  council-gate:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v5
        with:
          fetch-depth: 0

      - uses: amiable-dev/llm-council-action@v2
        with:
          skip-draft: true
          paths: |
            src/**
            tests/**
          upload-result: true
        env:
          OPENROUTER_API_KEY: ${{ secrets.OPENROUTER_API_KEY }}
```

Then require the `council-gate` job in the branch's protection rules or ruleset.

Why each part is there:

| Part | Reason |
|---|---|
| No `paths:` under `on:` and no `if:` on the job | A required check must report on every pull request. A job that a filter skips never reports, and the pull request waits forever. |
| `paths` and `skip-draft` as action inputs | The job always runs. When there is nothing to review, the action ends green with a `not_applicable` result and does not call the council. |
| `ready_for_review` in `types` | A pull request that leaves draft gets its review. Without it, the green `not_applicable` from the draft would stand. |
| `fetch-depth: 0` | The gate compares the merge commit with its parent. A shallow checkout has no parent. |
| The default `snapshot` | On `pull_request`, GitHub checks out a merge commit. The gate reviews it against its first parent, which is everything the pull request changes. Do not pass the head commit unless you also pass `base`; a head commit alone covers only its last commit, and the action refuses that. |
| No check for the API key | A missing key means no review, and that must fail. A step that skips the gate when the key is missing turns "not reviewed" into green. |
| `pull_request`, never `pull_request_target` | `pull_request_target` runs with your secrets on a pull request from a fork. Checking out the fork's code there gives it your API key. |
| `upload-result: true` | It stores the result JSON as an artifact named `council-gate-<head sha>`, for tools that read the result. **The result contains the findings.** Anyone who can read the repository can download it; for a public repository that is everyone. Leave it off if nothing reads it. |

The ignore file (`.llmignore`) is read from the base branch, not from the pull request. A pull request that edits it is reviewed under the rules already on the base.

## Reading the result from a tool

A tool that decides whether to merge must not read the colour of the check. A green check also covers `not_applicable`, and a check can belong to an older commit. Read the result document, described in [Gate JSON result](../reference/gate-json.md).

Find the document through the workflow run, not by artifact name alone. Accept it only when all of these hold:

1. The run belongs to the repository and the workflow file you expect.
2. The run's event is `pull_request`.
3. It is the latest attempt of the latest run for the pull request's current head commit.
4. The document validates against a `gate.schema_version` you know.
5. `gate.head_sha` is the head you are about to merge, and `gate.base_sha` is the base you expect. A result for an older base is stale.
6. `gate.outcome` is `pass`, or `not_applicable` with a reason you accept (`draft` should not be one of them for a merge).

Anything else is not ready.

Rule 6 matters for drafts in particular. Action 2.0.0 decided "draft" from the event that started the run. If a push and "ready for review" arrived within a few seconds of each other, GitHub could keep only the run for the push, whose event still said draft, and a ready pull request then showed green with `not_applicable` (`draft`). From 2.0.1 the action asks GitHub whether the pull request is still a draft and reviews it when it is not, or when GitHub does not answer. That needs `pull-requests: read` on the workflow token.

With `gh`:

```bash
run_id=$(gh run list --workflow council-gate.yml --event pull_request \
  --commit "$HEAD_SHA" --json databaseId,headSha --jq '.[0].databaseId')
gh run download "$run_id" --name "council-gate-$HEAD_SHA" --dir result
jq -e --arg head "$HEAD_SHA" --arg base "$BASE_SHA" '
  .gate.schema_version == 1
  and .gate.head_sha == $head
  and .gate.base_sha == $base
  and .gate.outcome == "pass"' result/council-gate-result.json
```

### The pull request can edit the workflow

A required status check runs the workflow file from the pull request, so a pull request can change it. Two ways to deal with that:

- **Repository rulesets with required workflows**, where your plan has them. They run the workflow from a ref the pull request does not control. Prefer this.
- Otherwise, have the reader check that the workflow file is unchanged in the pull request, and treat a change to it as needing a human.

## Fork pull requests

A fork pull request gets no secrets on `pull_request`, so the result is `not_run` and the check is red. Running the workflow by hand with `workflow_dispatch` does not help: that run is not attached to the pull request's commit, so branch protection does not see it.

What works: a maintainer who has read the pull request pushes its commits to a branch in the base repository and opens the pull request from there. That gives an ordinary run with secrets.

Otherwise a maintainer merges under whatever bypass the repository's rules give them. That is a human decision on the record. It is not a council pass.

## Dependabot

Workflows triggered by Dependabot read secrets from a separate store. Add the key there (**Settings → Secrets and variables → Dependabot**, or `gh secret set OPENROUTER_API_KEY --app dependabot`). A separate key with a low credit limit keeps the exposure small.

## Choosing what an unsure council does

`inconclusive` means the council reviewed and the result does not stand as a pass: `low_confidence`, or `incomplete_coverage` when a changed file was not reviewed. The default fails the check. `unclear-policy: pass` lets it through with a warning.

`--confidence-threshold` cannot change a verdict computed from structured findings, which the action turns on by default. It applies only when `verdict-source` is `legacy`.

## Moving from action v1

See [Migrating from v1](https://github.com/amiable-dev/llm-council-action#migrating-from-v1) in the action's README.
