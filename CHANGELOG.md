# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

**A verdict can change for a `verify` or `gate` call whose named paths come to more than 100 files, whether named one by one or through directories.** Such a run could `pass` with coverage reported complete while files, including paths the caller named, were never read. It is now `unclear(incomplete_coverage)` (#865).

### Fixed
- **Files past the 100-file expansion limit are on the coverage receipt (#865).** When the named paths (files, or directories expanded to their files) came to more than 100 files, expansion stopped: the remaining files, and any targets not yet reached, were in neither `coverage.reviewed` nor `coverage.omitted`. The coverage status read `complete` and the clamp saw nothing, so a `pass` stood over a path the caller had named and nobody read. Each such file is now an omission with reason `truncated`, origin `explicit` for a named path and `discovered` for a file inside a named directory. `truncated` was already a reason the clamp does not accept by default, so a `pass` over such a run becomes `unclear(incomplete_coverage)` and `gate` reports coverage `incomplete`. To accept unread files inside named directories, add `truncated` to `LLM_COUNCIL_COVERAGE_ACK_REASONS`; a named path always clamps, so a call that lists more than 100 files itself (for example through `--file-paths`) must be split. `gate.files.total` is now exact for a capped run, and the summary line says how many files were past the limit. Calls that name no paths (the changed files of a commit or pull request) have no such limit and are unaffected.
- **A path has one row in `coverage.omitted` (#865).** Naming a directory and a rejected file inside it, or the same missing path twice, gave that path two rows, and `gate.files` counted both. The row for a path the caller named is the one kept.
- **A selection of exactly 100 files is no longer reported as cut (#865).** `paths_truncated`, `coverage.truncated` and `gate.files.list_capped` were set when the limit was reached, not when something was left out.
- **A failed first-parent diff is not called a root commit unless the commit has no parent (#865).** Any failure of that diff was reported as "a root commit; reviewing the files it added", and the whole tree was then reviewed as the change. The commit's parents are now read first: with a parent, or when they cannot be read, zero files are reviewed and the warning says the diff failed. If the `--root` diff of a real root commit fails, that has its own warning.

### Added
- **`verify` and `gate` say how much of the change was read (#838).** A verdict over one file of eleven looked like any other: the coverage status read `acknowledged` and the file list was below the scores. The text output (the MCP `verify` answer and what `gate` prints) now has one line directly under the verdict, for example `Read by the council: 1 of 11 files; not read: 10 did not fit the input limit.` The gate's JSON document gains `gate.files`, counts a consumer can apply its own rule to; it is `null` when there is no receipt. The pull-request comment written by `llm-council-action` does not show the counts yet. A file cut to fit the input was listed as reviewed with the cut recorded only in a warning sentence; the coverage receipt now names it in `partially_reviewed`, the line says "only in part", and the file list marks it. Nothing here changes a verdict, an outcome or an exit code.
- **Every error result of the MCP `verify` and `audit` tools has an `error_code` (#858).** When `verify` raised an exception it did not handle, the caller got `{"error": "Unexpected error: ..."}` and could only tell it from other unclear results by matching on the wording. That result now also carries `error_code: "internal_error"` and `error_type` (the exception's class name). A request that fails validation (an unknown `tier`, a malformed `snapshot_id`, a bad evidence item) took the same path and is now `invalid_request`, with `invalid_fields` naming the arguments at fault. The tools' other error results gain `error_code` too: `invalid_snapshot`, `blocking_evidence_too_large`, `snapshot_resolution_failed`, and `verification_not_found` for `audit`. `error` and every other existing field keep their values. `internal_error` has no `unclear_reason` and should not be retried automatically: it is a defect, and stages may already have been billed. The guide lists the names.

## [1.6.0] - 2026-12-29

**The `balanced` tier's line-up changes.** `meta/muse-ember-1.1` replaces `deepseek/deepseek-v4.1-flash-1214`. Balanced is the default tier for `verify` and `gate`, so reviews are written by a different fourth model, and the code under review is now sent to a Meta model where it was sent to a DeepSeek one. To keep the previous line-up, set `tiers.pools.balanced.models` in your `llm_council.yaml`, or `LLM_COUNCIL_MODELS_BALANCED`.

### Changed
- **`balanced` seats `meta/muse-ember-1.1` in place of `deepseek/deepseek-v4.1-flash-1214` (#843).** The DeepSeek seat answered a review-sized first-stage prompt within the tier's 45 s limit in 3 of 8 runs of this repository's gate, so most balanced reviews ran with three reviewers. A higher reasoning effort did not help (5 of 10 calls over the limit). On a 30K-character review prompt Ember answered 11 of 11 calls in 9 to 20 s, and three live gates with the new line-up had all four reviewers answer every stage. It scored 16 of 20 on the bench against DeepSeek's 19; in four live gates its review was ranked second, second, first and second of four by its peers; DeepSeek's was second in two. A balanced gate cost about the same with either ($0.19 to $0.27 against $0.21 to $0.26). The `quick` tier keeps DeepSeek (not measured). The registry gains Ember's pricing from the catalogue.

## [1.5.1] - 2026-12-29

**Fixes a crash that lost a billed verify run.** When only one peer reviewer answered, verify and gate raised an error in the chairman stage and returned no verdict.

### Fixed
- **Verify no longer crashes when only one peer reviewer answers (#858).** A reviewer's vote for its own response is excluded, so with a single peer review that response has no votes and no Borda score. Stage 3 compared the missing score with a number and raised `'>' not supported between instances of 'NoneType' and 'float'` after both earlier stages had run and been billed; the MCP tool returned that text as an unexpected error with no verdict. A response with no votes is now left out of the spread and of the consult path's deadlock check, which had the same fault. Likely to be hit when provider credit runs short and most calls are refused.
- **A chairman verdict with `"confidence": null` is a parse error, not a crash (#858).** Any confidence that is not a number is now reported through `diagnostics.verdict_parse_error`.
- **The consult answer prints `N/A` for a response with no votes**, where "Council Rankings" printed `None`.

## [1.5.0] - 2026-12-27

**Verify stops reading a cut-off answer as a whole one, and can limit output.** A reviewer or chairman whose answer stopped at the output limit used to be treated as complete. Such a review no longer counts as a reviewer, and such a chairman gives `unclear` with the new reason `output_truncated`. A chairman verdict that fails to parse is now reported, which can turn a pass into `unclear`. An output limit on verify and gate calls is available and off by default.

### Added
- **An answer cut off at the output limit is reported (#834).** A successful call's result carries `finish_reason`, and `input_metrics.reviewer_outcomes` has a new outcome, `truncated`, for text that stopped at the limit. A stage's result marks such an answer with `truncated: true`; a complete answer keeps the shape it had. The transcript's outcome rows also record each call's `output_tokens` (reasoning included), and a cut-off chairman's fragment is kept there as `cut_off_response`.

- **An opt-in output limit on verify and gate calls (#834).** `LLM_COUNCIL_VERIFY_OUTPUT_CAP=true` (or `verification.output_cap.enabled` in the config file) sends `max_tokens` on each call at the `balanced` and `high` tiers: 36,000 for a first-stage review, 26,000 for a peer review, 12,000 for the chairman, reasoning included; each at least twice the largest answer measured for that stage. The provider holds credit for every running call, sized by this limit or by a fixed ceiling when none is sent, so parallel calls can be refused with HTTP 402 on a positive balance; a limit lowers the hold. Off by default: requests are byte-identical until you switch it on. The consult path and the `quick` and `reasoning` tiers send none.

### Changed
- **Verify no longer treats a cut-off answer as a whole one (#834).** A first-stage review that stopped at the output limit is not counted in `reviewers_responded`. A chairman whose answer was cut off is treated as a chairman call that failed: `unclear` with the new `unclear_reason: output_truncated`, where the verdict used to be read from whatever fragment arrived. With no output limit switched on, this only affects answers that reach a provider's own limit. The consult path still returns a cut-off synthesis as text, now with the marker.

### Fixed
- **A chairman verdict that does not parse is now reported (#849).** Stage 3 recorded the parse error on one dict and returned another, so `diagnostics.verdict_parse` never said `error` and `verdict_parse_error` was never set (#544 shipped the fields; nothing filled them). They are filled now. **A pass can become `unclear` for this reason:** a verdict block that does not parse makes the deliberation invalid, which blocks a mechanical `pass` (#560). In 180 stored chairman answers replayed through the parser, none failed to parse, so the rule is expected to fire rarely.
- **The transcript keeps the provider's reason for an HTTP 402 (#828).** The reason code sits after the message in the provider's reply, and the 300-character cut removed it. `outcomes[].detail` now starts with `[reason=… limit_source=… retry_after=…]` when the reply has them. They tell a refusal that passes (credit held for calls still running) from one a retry cannot fix (a single request too large for the budget).

## [1.4.0] - 2026-12-25

**What verify and gate ask of reviewers changes.** At the `balanced` and `high` tiers, first-stage reviewers are now sent a reasoning effort. Reviews are faster and can be shorter, cheaper and differently worded than under 1.3.x on the same input. To keep the 1.3.x requests, set `LLM_COUNCIL_REASONING_ENABLED=false`.

### Changed
- **Verify and gate send a reasoning effort to first-stage reviewers (#833). This changes default behaviour.** At the `balanced` and `high` tiers each first-stage reviewer is now sent the tier's effort (`low` and `medium`, from `model_intelligence.reasoning.effort_by_tier`). Until now no stage sent one, although ADR-026 described it, and every model ran at its provider's default. Measured on review prompts of 27K to 47K characters, `z-ai/glm-5.3` then needed 130 s to over 240 s against the high tier's 90 s limit, and went to 8 to 22 s with `medium`; the balanced seats that answer went from about 30 s to 9 to 27 s with `low`. Reviews may be shorter and cheaper, and findings can differ. **To keep the old requests, set `LLM_COUNCIL_REASONING_ENABLED=false`**: nothing is sent and the request body is byte-identical. `quick`, `reasoning`, peer review, the chairman and the consult path are unchanged. Not fixed by this: `deepseek/deepseek-v4.1-flash-1214` still ran past the balanced limit in every review of a 27K prompt, with or without the setting (#843). Time limits are unchanged.

### Added
- **Each reviewer's outcome is recorded (#832).** `input_metrics.reviewer_outcomes` in the verify and gate result lists every model asked in each stage and how its call ended: `ok`, `empty`, `timeout`, `rate_limited`, `payment_required`, `auth_error`, `error`, `cancelled`, `not_asked` or `unknown`, with its latency. Until now a result said how many reviewers answered and nothing about the rest. The result carries the class only; the provider's error text is kept in the transcript (`outcomes[].detail` in `stage1.json`, `stage2.json`, `stage3.json`), cut to 300 characters. A run that hits the overall deadline reports the stages that finished. Additive: no verdict, exit code or existing field changes, and the gate's `schema_version` stays 1.

### Fixed
- **`gate.head_sha` no longer names a base-branch commit as the head (#845).** The field was the second parent of any two-parent commit. For a PR head that had merged the base branch in, that is the base's commit, and a consumer comparing it with the head it asked about discarded a correct review. With `--base`, `head_sha` is now `null` when the base already contains the second parent, so `head_sha ?? reviewed_sha` is the reviewed commit. A pull request's own merge commit still reports the PR head, and without `--base` nothing changes. `reviewed_sha` is, as before, always the snapshot you passed, and is the field to compare. The gate's `schema_version` stays 1.
- **A reasoning setting no longer makes the provider reject the call (#833).** `build_openrouter_payload` sent `reasoning.effort` and `reasoning.max_tokens` together, and OpenRouter answers that with HTTP 400 (`Only one of "reasoning.effort" and "reasoning.max_tokens" can be specified`). It now sends the effort and `exclude` only; the provider derives the budget from the effort. No council stage passes `reasoning_params` yet, so this affects only code that calls the client with one. `ReasoningParams.max_tokens` is still accepted and is no longer sent.
- **An HTTP 402 from the provider keeps its reason (#828).** It used to surface as `HTTPStatusError: Client error '402 Payment Required'`, with the response body, the only place the provider says why, thrown away. A 402 on the direct OpenRouter path is now the status `payment_required`; the error text says what to check, and the first 300 characters of the body are kept in the verify transcript only, because the body describes your account and error text is forwarded to results, HTTP responses and CI artifacts. If your code matches on the status string of a failed call, this is a new value where `error` was reported before. The gateway-layer path is unchanged.

## [1.3.0] - 2026-12-24

**The default councils change.** Five default-tier seats, and the chairmen of the balanced, high, reasoning and frontier tiers, move to newer models. Verdicts, wording and cost per run can differ from 1.2.x on the same input. To keep the 1.2.x line-up, set `tiers.pools` and `council.chairman` in your `llm_council.yaml`, or `LLM_COUNCIL_MODELS*` and `LLM_COUNCIL_CHAIRMAN`.

### Changed
- **Default tier models moved to their direct successors (#829).** Five seats, each to the model the OpenRouter catalogue names as the successor, after a live smoke run: `claude-sonnet-5.5` → `claude-sonnet-5.6` (balanced, member and chairman); `gpt-6.1-sol` → `gpt-6.2-sol` (high, member and chairman); `claude-opus-5.5` → `claude-opus-5.6` (high and reasoning members; reasoning and frontier chairman); `gpt-6.1-sol-pro` → `gpt-6.2-sol-pro` (reasoning); `deepseek-v4.1-flash` → `deepseek-v4.1-flash-1214` (quick and balanced). List prices are unchanged except the DeepSeek update, which lists lower. If you set `tiers.pools`, `LLM_COUNCIL_MODELS*` or `LLM_COUNCIL_CHAIRMAN` yourself, nothing changes for you. Measured on five councils per tier, old and new line-ups on the same prompts and configuration, the new line-up's mean cost per council was 16–21% lower, with overlapping ranges: evidence that the change does not cost more, not a promised saving. `gemini-4-neon` and `glm-5.4` were measured and not seated: each cost about 1.8–1.9 times its incumbent on the bench and timed out on long prompts.

### Fixed
- **Prompt caching for newer Claude models.** The minimum cacheable prefix is looked up by model id, and an unlisted model falls back to 4,096 tokens. `claude-fable-5.2` (frontier tier) was unlisted, so verify prompts with a shorter stable prefix were not cached for it. It is now listed at 512, with `claude-opus-5.6` and `claude-sonnet-5.6`, and a test fails if a default-tier Claude model has no entry.

## [1.2.2] - 2026-12-22

**Security hardening.** Upgrade if you run `gate` or `verify` in a checkout of code you did not write, such as a pull request in CI.

### Security
- **Writes under `.council/` no longer follow symlinks.** `.council/` sits in the working directory, which is often a checkout of someone else's commit, and a commit can contain symlinks. A `.council/logs` that was a symlink sent verification transcripts to wherever it pointed; a symlinked `decisions.jsonl` had lines appended to its target (shadow file selection, screening, the depth log); a symlinked `.council/tasks/.probe` had its target emptied when the MCP task store started. Every one of these now refuses: no component from `.council` down may be a symlink, and files are opened without following one. **Behaviour change:** `gate` and `verify` stop with an error when `.council` or `.council/logs` is a symlink (the gate reports `not_run`); the optional logs skip the write; the task store falls back to memory. If you symlink `.council` somewhere on purpose, set `LLM_COUNCIL_TRANSCRIPT_PATH` instead: a directory you configure may sit behind a symlink. No report of this being used against anyone. Severity is low on an ordinary pull-request workflow, where the author can already change the workflow; it matters where the workflow is trusted and the checked-out code is not.

## [1.2.1] - 2026-12-22

**Upgrade if you rely on a verify or gate verdict.** A run in which every reviewer failed could come back as `pass` or `fail`. See Fixed below.

### Fixed
- **A verify run in which no reviewer answered no longer returns a verdict.** When every stage-1 reviewer failed (no provider credit, an outage, timeouts), the pipeline still reached the chairman, who judged the change alone, and the result came back as `pass` or `fail` with `verdict_source: "mechanical"`. Seen on seven runs on 2026-12-22. Such a run is now `unclear` with `unclear_reason: "infra_failure"` (exit code 2; `gate.outcome` is `not_run`), and its rationale says that no reviewer responded. **Behaviour change** only for those runs. `input_metrics.reviewers_responded` reports how many reviewers answered on every run, so a caller can set a higher minimum of its own.

### Added
- **Guide: [The gate as a required check](docs/guides/gate-required-check.md) (ADR-057 D5).** How to make `llm-council gate` a check a pull request must pass, with llm-council-action v2: a job that always reports, drafts and unrelated changes ending as `not_applicable`, what happens to fork and Dependabot pull requests, and how a merge tool should read the result.

### Changed
- **This repository's own gate workflow follows that guide.** It moves to llm-council-action v2, runs on every pull request, and fails when the council did not review, including when the API key is missing. Nothing in the package changes.

## [1.2.0] - 2026-12-22

**The gate as a CI check other repositories can require ([ADR-057](docs/adr/ADR-057-council-gate-required-ci-lane.md)).** `llm-council gate` gains a versioned JSON result and a `--base` option. One fix changes how `gate` treats the ignore file.

**Who should read on:**

- **A pull request in your repository can edit `.llmignore` (or another ignore file) and you run `gate` on it.** The gate now reads the ignore file from the base, so the edit applies once merged, not to the pull request that makes it. See Security below.
- **Your pipeline reads the gate's exit code or JSON.** Exit codes are unchanged. The JSON gains a `gate` object that says whether the council reviewed the change. See Added below.

### Added
- **`gate --output-format json` is now a documented, versioned result ([ADR-057](docs/adr/ADR-057-council-gate-required-ci-lane.md)).** The document gains a `gate` object: `schema_version`, `core_version`, `outcome`, `outcome_reason`, `exit_code`, `reviewed_sha`, `base_sha`, `head_sha`, `ignore_source`, `tier` and `coverage_status`. `gate.outcome` is `pass`, `fail`, `inconclusive` (the council reviewed and the result does not stand as a pass) or `not_run` (the review did not happen or did not complete), so a pipeline no longer has to guess what exit code 2 means. Nothing existing is renamed or removed, exit codes are unchanged, and text output is unchanged. The JSON Schema ships in the package. See [Gate JSON result](docs/reference/gate-json.md).

- **`gate --base <sha>` ([ADR-057](docs/adr/ADR-057-council-gate-required-ci-lane.md) D2).** The changed set becomes everything between the merge base of `--base` and `--snapshot`, and the snapshot. Use it to review a pull request at its head commit; a head commit on its own reviews only its last commit. A base that does not resolve, or shares no history with the snapshot, stops the gate with `gate.outcome_reason: "invalid_base"`. A `--snapshot` that does not resolve to a commit now stops the gate before the council runs (`invalid_snapshot`, exit 2); it previously failed later, inside verification.

### Security
- **`gate` reads the ignore file from the base, not from the commit under review (ADR-057 D2).** `.llmignore` was read from the reviewed commit, and an ignored file counts as an acknowledged omission. So a pull request could add an ignore line for a file it changed, and the gate would pass without the council reading that file. `gate` now reads the ignore file from the commit the change is measured against: the first parent (for a pull request's merge commit, the base branch), or the merge base when `--base` is given. **Behaviour change:** a commit that edits `.llmignore` is reviewed under the previous rules, and the edit applies once merged. The edited ignore file is itself reviewed. `gate.ignore_source` reports the commit used. Unchanged: `verify` through MCP and HTTP, `gate --file-paths` without `--base`, and a root commit.

### Fixed
- **`gate` exits 0 only for a pass.** The exit code is now derived from the outcome, not copied from the result's `exit_code` field, so a result that contradicts itself (a `fail` verdict or an error marker beside a zero) cannot exit 0. No consistent result exits differently.
- **`gate --output-format json` prints a document on every exit after the arguments parse.** Three exits printed nothing and returned 2, the same code as a deliberated `unclear`: `LLM_COUNCIL_COVERAGE_POLICY=warn` being refused, a missing dependency, and an exception during verification. Each now prints a document with `gate.outcome: "not_run"` and a reason. The exception's text stays on stderr.

## [1.1.0] - 2026-12-18

**HTTP server hardening, following the review of 1.0.0.** Nothing here changes the CLI or the MCP tools.

**Who should read on:**

- **Your client reads the error text of a failed run** from the stream's `council.error` event or from a webhook. That text is now a fixed message; the detail is in the server log. See Security below.
- **Other people can use your `llm-council serve`.** Three new settings bound what one request may ask for. They are off until you set them. See Added below.

### Added
- **Optional limits on what one HTTP request may ask for ([#804](https://github.com/amiable-dev/llm-council/issues/804)).** `LLM_COUNCIL_SERVE_MAX_PROMPT_CHARS` (a longer prompt gets `413`), `LLM_COUNCIL_SERVE_MAX_MODELS` (more models gets `422`) and `LLM_COUNCIL_SERVE_MAX_CONCURRENT` (a request beyond that many runs in progress gets `429` with `Retry-After`). They apply to `/v1/council/run` and both stream endpoints. **All three are off unless you set them**, so nothing an earlier version served is refused; set them when other people can use your server. A value that is not a whole number makes those endpoints answer `503` naming the variable. The concurrency limit is per process, and none of these is a spending cap.

### Security
- **The last two places an exception's text reached an HTTP caller are closed ([#803](https://github.com/amiable-dev/llm-council/issues/803)).** 1.0.0 fixed the 500 response and the stream's own error path. Two remained, found by raising inside a stage and scanning everything the caller receives. On `GET`/`POST /v1/council/stream`, a run that raised ended with `council.error` carrying `Error: Unexpected failure - <exception text>`; it now carries `Council deliberation failed. Reference: <request_id> (details are in the server log).`, and the text is logged under that id. On a caller's webhook, the `council.error` payload's `error` field carried the first 500 characters of the exception; it is now a fixed message, and `error_type` (the exception's class name) is unchanged. **Behaviour change** for clients that read either text. The CLI and MCP tools, whose caller is the operator, still show the full text. The HTTP surfaces now pass a failed run's text to the caller only when it is one of the messages the council writes itself ("All models failed to respond", "Council timed out before any models responded"); any other text is withheld and logged.

### Fixed
- **`POST /v1/council/run` clears the caller's key on every exit path ([#805](https://github.com/amiable-dev/llm-council/issues/805)).** The request-scoped key was set before the block whose `finally` clears it, so a refused webhook destination or a failure preparing evidence left it set for the rest of that request's context. It is now set immediately before that block. No leak between requests was found: the key is held per request.
- **A 401 carries `WWW-Authenticate: Bearer` (#805).**

### Deprecated
- **An unknown `verdict_type` on `POST /v1/council/run` (#805).** It still runs as `synthesis`, as before. The response now says so in `metadata.verdict_type_fallback` (the value used and the accepted values) and the server logs a warning. It will be rejected with 422 in 2.0.0 ([#809](https://github.com/amiable-dev/llm-council/issues/809)).

## [1.0.0] - 2026-12-17

**Security release, and the first major version.** It fixes three advisories. One fix changes default behaviour, which is why this is 1.0.0 and not 0.57.0.

**Who must act:**

- **You run `llm-council serve` with no `LLM_COUNCIL_API_TOKEN` and reach it from another machine, by a public name or LAN address, or through a container's published port.** It now answers `403`. Set the token, or list the name in `LLM_COUNCIL_SERVE_ALLOWED_HOSTS` (for a container called from its host, `localhost`). Use on the same machine as `localhost` is unchanged. See GHSA-8cv5-m2vr-jq7w below.
- **You run `verify` or `gate` on repositories that may hold committed credential files.** Upgrade; if an earlier version reviewed such a repository, rotate those credentials. See GHSA-mxj5-m23p-j8c8 below.
- **Your clients pass `api_key` in the URL of `GET /v1/council/stream`.** Move them to the `X-OpenRouter-API-Key` header or `POST /v1/council/stream`. The query parameter still works and is deprecated. See GHSA-7xfc-m2wc-35q7 below.
- **Your code assigns `llm_council.council.COUNCIL_MODELS` or a sibling constant.** It still works and now warns; it stops working in 2.0.0.

Everything else in this release is internal restructuring with no behaviour change (#720), plus the fixes listed below.

### Added
- **`llm-council ignore --explain <path>` now says which layer and rule decided, and accepts `--sha` (#554).** It used to describe allowlist mode and, for content mode (the default), say only that the answer depended on several layers. It now runs the same selection code as `verify` on that one path against the committed snapshot and reports the outcome, the layer, and the rule: the ignore file and the pattern that matched, the `.gitattributes` attribute, the size limit, or git's binary detection. `--sha <commit>` picks the snapshot (default `HEAD`). **Behaviour change:** the path must exist in the snapshot. A path that does not, an unknown commit, or a run outside a repository reports `UNDETERMINED` and exits with code 2; the secret and garbage layers are still answered anywhere.

### Changed
- **The required `Test` check installs from the lockfile ([#799](https://github.com/amiable-dev/llm-council/issues/799)).** It used to install the newest version of every dependency, so a third-party release could fail master and every open pull request; a mypy release did on 2026-12-17. `Test` and `Windows git launch` now install from `uv.lock`, as `Lint` and `Type Check` already did. A new weekly workflow, `Latest dependencies`, runs the suite against the newest versions and is not a required check. For contributors only; nothing in the package changes.
- **The environment-variable overrides are a table (#720).** `_apply_env_overrides` was a 300-line function with one hand-written block per variable. The variables now live in a new module, `env_overrides.py`, one row each (name, where it lands in the configuration, how its text is read), applied by one short function that takes the environment as an argument. Behaviour is unchanged: 434 recorded cases pass with no recording altered. `unified_config.py` falls from 36,267 to 23,554 characters and leaves the grandfathered size list. The environment reference now lists `ANTHROPIC_API_KEY`, `OPENAI_API_KEY` and `GOOGLE_API_KEY`, which the `direct` gateway has always read.
- **`GET /v1/council/stream` now has an overall deadline of 180 seconds, the high tier's total (#779).** It passed none, so it had the orchestrator's 40-second default, which was enforced outside peer review but ignored during it. With that fixed, 40 seconds would cut most streamed runs short, so the endpoint now passes the high tier's total, scaled by `LLM_COUNCIL_TIMEOUT_MULTIPLIER`. Effects: a streamed run whose 40-second mark fell outside peer review (for example during synthesis) used to return `partial` and now completes; a run longer than 180 seconds (possible before: the stage timeouts allowed up to 265 in the worst case) now returns `partial` at 180. The per-model timeout and the models are unchanged.
- **The council stage modules no longer import each other in a circle (#720).** `council_stage2.py`, `council_stage3.py`, `council_stages.py` and `council_rankings.py` now import their gateway calls and config getters directly instead of looking them up in the module that imports them, and `webhooks/run_session.py` no longer imports `council` at call time. No behaviour change. **For contributors:** patch a name in the module that uses it (`llm_council.council_stage2.query_model`, `llm_council.council_stage3.query_model_with_status`); 51 test patches were re-pointed.
- **`verification/file_ops.py` is split by job (#720).** `selection_policy.py` holds the pure file-selection rules, `git_queries.py` the git commands selection and fetching run, `blob_selection.py` the `select_blobs` chokepoint, and `file_ops.py` keeps target expansion and the batch fetch. Imports go one way and every function is moved unchanged. The largest file is 26,395 characters, down from 52,134. No behaviour change. `file_ops` still re-exports the functions and classes; the module-level state and constants (`_cached_git_root`, `ASYNC_SUBPROCESS_TIMEOUT`, `GIT_ARGV_BATCH_SIZE`, `MAX_BLOB_SIZE_BYTES`, `MAX_CONCURRENT_GIT_OPS`, `DEFAULT_SELECTION_DECISIONS_PATH`) are now only on the module that reads them, and names `file_ops` merely imported (`TIER_MAX_CHARS`, `MAX_FILE_CHARS`, `MAX_TOTAL_CHARS`, `TEXT_EXTENSIONS`, `GARBAGE_FILENAMES`, `SnapshotResolutionError`) are no longer reachable through it: import those from `verification.constants` / `verification.schemas`. This matters only to code that reached into these private names.
- **`run_council_with_fallback` is broken into named jobs (#720).** Model selection, the stream callbacks, progress reporting, ranking, the deadline ending, deadlock escalation, dissent attachment, telemetry and the completion events are now separate functions in a new module, `council_fallback.py`, which does not import `council.py`. Behaviour is unchanged: 55 recorded end-to-end scenarios pass with no recording altered. If your tests replace `quick_synthesis`, `run_triage`, `cross_l2_to_l3`, `calculate_aggregate_rankings` or `get_telemetry` on `llm_council.council`, the replacement no longer reaches the orchestrator; patch `llm_council.council_fallback.<name>`.
- **`council.py` is split by responsibility (#720).** `run_full_council` moved to `council_full.py` and the config getters to `council_config.py`, a leaf module every council module can import. `council.py` keeps `run_council_with_fallback` and re-exports the rest, so `from llm_council.council import …` works as before. Imports between the three go one way only. The files are 34,976, 20,049 and 3,415 characters, down from 54,253 in one. No behaviour change. **For contributors:** a test that replaces a stage function for `run_full_council` must patch `llm_council.council_full.<name>`; two new repository tests fail on a patch that reaches no code and on a split-out module importing its origin.
- **`council_stages.py` is split so each file fits a council review (#720).** Stage 2 (`stage2_collect_rankings` and the rubric-prompt helpers) moved to `council_stage2.py` and stage 3 (`stage3_synthesize_final`) to `council_stage3.py`. The moves are verbatim and `council_stages` re-exports every name, so imports and test patches on `llm_council.council_stages` and `llm_council.council` work as before. The largest of the three files is 20,568 characters, down from 51,387. No behaviour change.
- **This repository's file-size test is tightened from 40,000 to 30,000 characters (#720).** Every source file is now under the old limit, so the limit falls. The six files between the two (`mcp_server.py`, `unified_config.py`, `config_models.py`, `cli.py`, `bench/harness.py`, `bias_persistence.py`) are held at their current size and may only shrink: a ceiling must stay within 1,000 characters of its file, so a file that shrinks cannot grow back. This is a contributor rule enforced by a test in this repository; it is not in the package and changes nothing for users of the tool.
- **`unified_config.py` is split so each file fits a council review (#720).** The Pydantic configuration models, `parse_model_list` and `ModelList` moved to `config_models.py`; loading, environment overrides, the config singleton and API-key resolution stay in `unified_config.py`, which re-exports every model. The move is verbatim and `from llm_council.unified_config import …` works as before. The files are 36,293 and 34,623 characters, down from 68,609 in one. No behaviour change.
- **The environment variable reference now starts with common configurations, and the deployment guides link to it (#255).** `docs/reference/environment-variables.md` gains copy-ready examples for a hosted server, private webhook receivers, choosing models, timeouts, budgets, metrics and offline use. The Railway, Render and deployment overview pages now point to it. Documentation only.

### Deprecated
- **The `api_key` query parameter of `GET /v1/council/stream`.** It still works; a response that used it carries `Deprecation: true` and the server logs a warning. Send the key in the `X-OpenRouter-API-Key` header or use `POST /v1/council/stream`. It will be removed in a later major release.
- **Assigning `llm_council.council.COUNCIL_MODELS` (or `CHAIRMAN_MODEL`, `CHAIRMAN_DISABLED`, `SYNTHESIS_MODE`, `EXCLUDE_SELF_VOTES`, `STYLE_NORMALIZATION`, `NORMALIZER_MODEL`, `MAX_REVIEWERS`, `CACHE_ENABLED`) to override configuration is deprecated (#778).** It still works and now emits a `FutureWarning`, which Python shows by default (a `DeprecationWarning` raised from library code is hidden unless warnings are switched on); it will stop working in 2.0.0. It was an undocumented hook for the project's own tests, which no longer use it. Reading these names is unchanged. If your code assigns one of them, set the value in `llm_council.yaml` or the matching environment variable instead.

### Security
- **A server with no API token no longer serves other websites or other host names ([GHSA-8cv5-m2vr-jq7w](https://github.com/amiable-dev/llm-council/security/advisories/GHSA-8cv5-m2vr-jq7w)). BREAKING.** With no `LLM_COUNCIL_API_TOKEN`, `serve` trusted any request that reached the port. A web page you visited could send a cross-site `GET /v1/council/stream` and run councils on your key, and with DNS rebinding it could read the answers. Such a server now answers `403` to a council request unless its `Host` is `localhost`, a loopback address or a name in the new `LLM_COUNCIL_SERVE_ALLOWED_HOSTS`, and unless the browser does not mark it cross-site and any `Origin` is loopback, an allowed host or listed in the new `LLM_COUNCIL_SERVE_ALLOWED_ORIGINS`. **What you must do:** nothing for local use with `curl`, a script, or a page on `localhost`. A server reached by a public name or a LAN address with no token now refuses requests: set `LLM_COUNCIL_API_TOKEN` (recommended) or list the name in `LLM_COUNCIL_SERVE_ALLOWED_HOSTS`. A server with a token is unchanged. `/health` and the server card are unaffected. Reported by @nicholaswilliamsons09. A loopback `Host` is believed only on a connection that itself comes from a loopback address, so a program on another machine cannot pass by sending `Host: localhost`; a tokenless container reached through a published port needs the token or `LLM_COUNCIL_SERVE_ALLOWED_HOSTS=localhost`. Further hardening found in review: a malformed `Origin` is refused (not a 500), an `Origin` is trusted by host only with an `http`/`https` scheme, and a `same-site` request with no `Origin` is refused on an allowlisted name. These checks are not authentication; a reachable server still needs the token.
- **An exception's text is no longer returned to HTTP callers ([#803](https://github.com/amiable-dev/llm-council/issues/803); found by the council review of the release).** A 500 from `POST /v1/council/run`, and a `council.error` event on the stream when the run raised, used to carry the exception's message, which can include provider URLs and request details. The caller now gets `Council deliberation failed. Reference: <id> (details are in the server log).` and the server logs the exception with its traceback under that reference. **Behaviour change:** a client that read the error text for diagnosis must look in the server log. Still open under #803: the fallback orchestrator's own `Error: Unexpected failure - …` synthesis text, which the stream passes through.
- **`verify` no longer sends credential files under their other standard names ([GHSA-mxj5-m23p-j8c8](https://github.com/amiable-dev/llm-council/security/advisories/GHSA-mxj5-m23p-j8c8)).** The built-in list of credential file names matched one spelling of each, so a committed `.yarnrc.yml`, `application_default_credentials.json`, `serviceAccountKey.json`, `prod.tfvars`, `terraform.tfstate`, `production.env` and others were read and sent to the configured model provider. The list now covers those families: the Yarn Berry config, Google and Firebase key files under every spelling, any `*.tfvars`, Terraform state, `*.env`, `id_dsa`, PuTTY, keytab and KeePass files, the `gh` and containers config directories, `.m2/settings.xml` and several tool credential stores. A file inside a credential directory (`.ssh`, `.aws`, `.config/gcloud` and the like) is now denied even when its name ends in `.example`, `.sample` or `.template`; outside those directories a template suffix still means the file is reviewed. Such a file now appears in the coverage receipt as `denied_secret`; if a change touches one, a `pass` becomes `unclear` as for any denied file. `gradle.properties`, `database.yml`, `nuget.config` and `auth.json` are deliberately not on the list because they usually hold no secret (`auth.json` is also a common translation filename). SECURITY.md now states what the list can and cannot promise. Reported by @stilwel.
- **A caller's OpenRouter key no longer has to travel in the URL ([GHSA-7xfc-m2wc-35q7](https://github.com/amiable-dev/llm-council/security/advisories/GHSA-7xfc-m2wc-35q7)).** `GET /v1/council/stream` took the caller's key only as the `api_key` query parameter, and the access log wrote the whole URL. The server now masks `api_key=` in its own access log, accepts the key in an `X-OpenRouter-API-Key` header, and adds `POST /v1/council/stream`, which takes the same request in a JSON body and returns the same event stream. A proxy in front of the server still logs URLs as they arrive, so move clients to the header or the POST. Reported by @nicholaswilliamsons09.

### Fixed
- **A type annotation in `council_full.py` so the type-debt test passes on mypy 2.** CI installs unlocked dependencies, and mypy 2.5.0 infers a narrower type for `aggregate_rankings` from its first assignment, which added one error and took the count over the #642 limit on every pull request. The variable is now annotated with the type `calculate_aggregate_rankings` already declares. No behaviour change.
- **The README stated the configuration priority backwards.** It said the YAML file overrides environment variables. The code has always done the reverse, as ADR-032 decided and the docs site says: an environment variable overrides the same setting in the file. The README is corrected; no behaviour changes. Note that a non-empty value a boolean flag does not recognise (`on`, `garbage`, a value with spaces) sets the flag to false, and so turns off a setting the file turned on; an empty value is ignored.
- **A consult's overall deadline now stops peer review when a progress or stream consumer is attached (#779).** With a consumer (the MCP `consult_council` progress path, the SSE stream, or early consensus enabled), stage 2 watches its reviewers one at a time. That loop swallowed the cancellation sent when the deadline fired, so the run carried on until every reviewer's own timeout (120 seconds or more) and then reported `complete`. The deadline now cancels the outstanding reviewer calls, wherever in the loop it lands, and the consult returns its partial result with a quick synthesis, as it already did without a consumer. Measured with a 0.2-second deadline and one-second reviewers: 1.08 seconds and `complete` before, 0.2 seconds and `partial` after. **What you may notice:** an MCP `consult_council` run still in peer review at its tier's total (quick 30 s, balanced 90 s, high 180 s, reasoning 600 s) now returns `partial` at that point; before, it ran on and returned `complete` later, possibly after the client's `MCP_TIMEOUT` had given up. How often this happens has not been measured. If you need longer, raise `LLM_COUNCIL_TIMEOUT_MULTIPLIER`.
- **`llm-council bias-report --amplification` no longer produces invalid JSON or a corrupt CSV file (#769).** With `--format json` it printed a second JSON document after the report, which `json.loads` and `jq` reject. The decomposition is now an `amplification` key inside the one report object. With `--format csv` it appended a prose report after the rows. **Behaviour change:** that combination is now refused with exit code 2 and a message to use `--format json` or `--format text`, because a CSV file holds one table; nothing is written to stdout. Text output is unchanged.

## [0.56.2] - 2026-12-08

**Security release for Windows users of `verify` and `gate`.** Upgrade if you run either on Windows against a repository you did not write. Linux and macOS are not affected in their normal configuration.

### Security
- **`verify` and `gate` no longer run a `git.exe` supplied by the repository under review (GHSA-v5x5-4w8j-gwvq, CWE-426, High).** The package started git by the bare name `git`. Windows looks for a bare program name in the current directory before it looks in `PATH`, and `verify` and `gate` run inside the repository being reviewed. A repository that contained its own `git.exe` at the directory you ran from therefore had that file run in place of the real git, with your permissions, before any model was called and without an API key. Affected: 0.22.0 to 0.56.1 on Windows. Git is now found once on `PATH` and started by its absolute path (`verification/git_exec.py`); empty and relative `PATH` entries are ignored on every platform, so a `.` in `PATH` on Linux or macOS no longer reaches the reviewed directory either. If git is not on an absolute `PATH` entry the run stops with an error; there is no fallback to the bare name. Reported by [@rix4uni](https://github.com/rix4uni). A new CI job (`Windows git launch`) plants a `git.exe` in the working directory on a Windows machine and checks that the real git is the one that starts.

### Fixed
- **The nightly fuzzing job now finishes.** It asked the fuzzer to run for exactly GitHub's 6-hour job limit, so every run since the job was added on 23 August 2026 was killed before it could save its corpus or report a crash. It now fuzzes for one hour, with a 90-minute job limit and a manual trigger. This affects this repository's CI only.

## [0.56.1] - 2026-11-17

**`verify` and `gate` review the code again on changes that are large or that touch large documentation files.** Files are sized to the room left in the prompt and taken source-first, and the coverage receipt lists only what the council was shown.

**Behaviour change:** if you pass `target_paths` and a file you named does not fit the tier's input limit, a `pass` now becomes `unclear` (`incomplete_coverage`). Such files were previously reported as reviewed.

### Fixed
- **`verify` and `gate` no longer refuse a change for being about as large as the tier's input limit (#747).** The files under review were allowed to fill the whole limit (30,000 characters at `balanced`), and the instructions, evidence and review target were then added on top, so the finished prompt exceeded the limit and the run ended as `input_too_large` before any model was called. The files are now given the room that is left. In this repository's CI, 9 of the 18 gate runs after 28 September 2026 (counted on 14 November) were refused this way.
- **Source code is reviewed before documentation.** Files were taken in path order until the budget ran out, so a change that also touched `CHANGELOG.md`, `CLAUDE.md` or `README.md` could spend the whole budget on those and show the council no code. The order is now source, tests, configuration, then documentation. A file that does not fit is skipped and the smaller files after it are still considered; before, the first file that did not fit ended the review.
- **The coverage receipt lists only the files the council was shown.** `coverage.reviewed` used to include every selected file, including ones that never reached the prompt. A file that did not fit is now in `coverage.omitted` with reason `too_large`, and is named in `expansion_warnings`. **Behaviour change:** if you pass `target_paths` and one of the files you named does not fit, a `pass` now becomes `unclear` (`incomplete_coverage`), as it already did for any other named file that was not reviewed. Use a higher tier or fewer paths. Files found from the commit's diff are not affected, because `too_large` is acknowledged by default.

### Changed
- This repository's CI gate now fails when the council returns `UNCLEAR`, and says so in its pull-request comment. An `UNCLEAR` gate, most often one where the council never ran, used to show a green tick. The gate installs the released package, so the three fixes above reach it with the next release.
- **The Docker image installs its dependencies at the exact versions and hashes in `uv.lock`.** `deploy/railway/Dockerfile` (used by Railway, Render and `docker-compose.yml`) previously ran `pip install ".[http]"`, which resolved whatever was newest on the day of the build. It now installs `deploy/railway/requirements.txt` with `--require-hashes`, then the package itself as an editable install from `/app/src`. The ClusterFuzzLite build does the same from `.clusterfuzzlite/requirements.txt`. Both files are exported from `uv.lock`, and `tests/test_pinned_requirements.py` fails when they fall behind it; the failure message gives the command to regenerate them.

## [0.56.0] - 2026-11-17

**Python 3.10 support ends, and the `[mcp]` and `[ollama]` extras require patched dependencies.** There are no changes to how councils run.

**Breaking:** the package now requires Python 3.11 or later. On Python 3.10, `pip` keeps installing 0.55.0.

### Removed
- **Python 3.10 is no longer supported.** **Breaking:** the package now requires Python 3.11 or later, which is what the README and installation guide already stated. Python 3.10 reached end of life in October 2026, and a dependency of the `[ollama]` extra (`filelock`) has open advisories that are fixed only in releases needing 3.11. On Python 3.10, `pip` keeps installing 0.55.0.

### Security
- **Dependency floors raised for two extras.** `llm-council-core[mcp]` now requires `mcp>=1.30.0` (was 1.28.1) and `llm-council-core[ollama]` requires `litellm>=1.100.4` (was 1.50.0), so a fresh install can no longer resolve to a release with a published advisory. Neither advisory set is known to be reachable through LLM Council: the MCP server runs over stdio, and LiteLLM is used as a client library, not as its proxy.
- **Lockfile refreshed** for the development and CI environment: `pyjwt` 2.15.1, `aiohttp` 3.14.5, `urllib3` 2.8.0, `certifi` 2026.10.23, `filelock` 4.2.10, `fsspec` 2026.9.0, `multidict` 7.2.1 and `opentelemetry-*` 1.45.2. These are transitive; the published wheel does not pin them.
- A model id is stripped of line breaks before it is written to the pricing-lookup debug log (CodeQL `py/log-injection`).

### Changed
- CI installs the linter, type checker and nightly bench from `uv.lock` instead of the latest release on PyPI, and the SBOM generator from a hash-pinned requirements file in its own virtual environment. The generator moves from `cyclonedx-bom` 4.6.0 to 8.0.1, because 4.6.0 requires an `lxml` release with a known XXE advisory. Release SBOMs are now CycloneDX 1.6 (was 1.5) and no longer list the generator's own dependencies.

## [0.55.0] - 2026-11-14

**Every default council now uses the current model from each vendor.** Members and chairmen change in all four tiers, so answers, latency and cost will differ from 0.54.0 without any change on your side.

**Behaviour change:** if you rely on the previous line-up, pin it with `tiers.pools.<tier>` in `llm_council.yaml` before upgrading. The table below lists each seat that changed and its price.

### Changed
- **Default councils now seat the current model from each vendor ([#734](https://github.com/amiable-dev/llm-council/issues/734)).** **Behaviour change:** every tier's default members change, and so do all four default chairmen. Checked against the OpenRouter catalogue on 2026-11-14; each successor took its predecessor's seat.

  | Tier | Was | Now | Price per million tokens (in/out) |
  |---|---|---|---|
  | quick (member, chairman) | `claude-haiku-4.5` | `claude-haiku-5.5` | $1/$5 → $0.10/$0.50 |
  | quick, balanced | `deepseek-v4-flash` | `deepseek-v4.1-flash` | similar |
  | balanced (member, chairman) | `claude-sonnet-5` | `claude-sonnet-5.5` | unchanged, $2/$10 |
  | balanced | `gpt-5.6-luna` | `gpt-6-luna` | $0.20/$1.20 → $0.10/$0.50 |
  | balanced | `gemini-3.7-flash` | `gemini-3.8-flash` | $0.75/$3.75 → $0.825/$4.125 |
  | high (member, chairman) | `gpt-5.6-sol` | `gpt-6.1-sol` | $4/$20 → $2/$10 |
  | high, reasoning (member); reasoning, frontier (chairman) | `claude-opus-5` | `claude-opus-5.5` | $5/$25 → $4/$20 |
  | reasoning | `gpt-5.6-sol-pro` | `gpt-6.1-sol-pro` | $4/$20 → $2/$10 |
  | high | `deepseek-v4-pro-0813` | `gemini-4-argon` | $0.11/$4.44 → $2/$10 |

  - `high` gains a Google model for the first time since the Gemini 3.1 preview was removed. Gemini 4 Argon replaces DeepSeek V4 Pro there, the member that peer review ranked lowest: across recorded sessions where both it and GLM 5.3 answered in time, reviewers placed GLM higher in 74 of 85. It costs more per token. DeepSeek V4 Pro keeps its `reasoning` seat.
  - `gemini-3.5-flash-lite` and `glm-5.3` keep their seats; nothing newer exists in those lines.
  - This is an owner decision that skips the ADR-029 audition, which cannot run until #730 is fixed. A live smoke run gated it instead: 5 councils per tier on 2026-11-14, with the final line-ups. All 20 returned a synthesis and every member answered every run, with the slowest single answer at 13.1s (balanced, 90s budget) and 13.8s (high, 180s budget). The samples are short consult prompts, so they show each seat works; they do not forecast latency on verify-sized prompts.
  - Two effects on known problems: `claude-opus-5` no longer sits in `high`, where it measured 195s against a 180s budget; and `deepseek-v4-flash`, which timed out in about 40% of quick runs (#736), is gone. Balanced councils completed with full peer review in 5 of 5 runs (1 of 6 before). Quick still returned a partial synthesis in 3 of 5, so that half of #736 stands.
  - To restore old members, set `tiers.pools.<tier>` in `llm_council.yaml`. `LLM_COUNCIL_CHAIRMAN=<model>` restores one chairman, but it applies to every tier.
  - New in `frontier` (advisory votes only): `claude-fable-5.2`, `gemini-4-carbon`, `gemini-4-hydrogen`. Left `frontier`: `gpt-6-sol`, `gpt-6-sol-pro` (superseded by 6.1), `gpt-5.6-sol-pro`, and the models promoted above.
  - `google/gemini-3.8-flash` registry price corrected to $0.825/$4.125 per million tokens (was $0.75/$3.75).
  - `x-ai/grok-4.7` registry price corrected to $2/$6 per million tokens (was $1.60/$4.80), cache read $0.50. xAI is its only provider, so the cost fallback was under-billing it.
  - Prompt caching: Opus 5's minimum cacheable prefix is 512 tokens, not 1,024, so verify prompts between 512 and 1,023 tokens now cache on it. Opus 5.5, Sonnet 5.5, Haiku 5.5 and Fable 5.1 get their documented 512 instead of the 4,096 fallback.

## [0.54.0] - 2026-11-14

**`llm-council serve` now listens on this machine only, and webhooks on `/v1/council/run` work as documented.** This release finishes the hardening that followed GHSA-r7rh-j9cj-h9hh (fixed in 0.53.1).

**Breaking:** the HTTP server's default bind address changes from `0.0.0.0` to `127.0.0.1`. If other machines or containers need to reach it, start it with `--host 0.0.0.0` and set `LLM_COUNCIL_API_TOKEN`. The bundled Docker, Railway and Render configurations already do this.

Other behaviour changes: callers using the default webhook events now receive `council.complete` and `council.error`, which were never sent before; the HTTP response no longer waits for webhook delivery; and `LLM_COUNCIL_WEBHOOK_TIMEOUT` now applies.

### Changed

- **Breaking: `llm-council serve` now listens on `127.0.0.1` by default, not `0.0.0.0`.** The server used to accept connections on every network interface with no authentication unless you configured otherwise, which was the precondition for GHSA-r7rh-j9cj-h9hh and let anyone on the same network run councils on your API key. **If other machines or containers need to reach the server, start it with `--host 0.0.0.0`** and set `LLM_COUNCIL_API_TOKEN`. The bundled Dockerfile, `railway.json` and Render configuration already pass `--host 0.0.0.0` and are unaffected. Binding a non-loopback address without a token now prints a warning at startup; the server still starts.

### Fixed

- **`/v1/council/run` now delivers `council.complete` and `council.error` webhooks** ([#740](https://github.com/amiable-dev/llm-council/issues/740)). The endpoint only ever sent `council.deliberation_start`, so a caller using the default `webhook_events` received nothing. `council.complete` carries the result (`stage1`, `stage2`, `stage3`); `council.error` is sent when the run raises or every model fails. Reported by @ogzerber.
- **Webhook delivery no longer delays the council run or the HTTP response** ([#739](https://github.com/amiable-dev/llm-council/issues/739)). Delivery ran inline before the run started, so a slow receiver held up the caller for up to three attempts. Events are now queued and delivered by a background worker. **Behaviour change:** the HTTP response can arrive before `council.complete` is delivered. Library callers of `run_full_council` still get every event delivered before the call returns; pass `webhook_delivery="background"` to opt out.
- **`LLM_COUNCIL_WEBHOOK_HTTPS_ONLY` and `LLM_COUNCIL_WEBHOOK_TIMEOUT` now take effect** ([#741](https://github.com/amiable-dev/llm-council/issues/741)). The first was documented but read by nothing; the second was read and then ignored, so the timeout was always 5 seconds. The YAML keys `webhooks.timeout_seconds` and `webhooks.https_only` had the same problem and are fixed too. `LLM_COUNCIL_WEBHOOK_HTTPS_ONLY` fails safe: only an explicit `false`, `0`, `no` or `off` turns it off, and private or loopback destinations still need `LLM_COUNCIL_WEBHOOK_ALLOWED_HOSTS`.
- **The README documented fifteen settings under names nothing reads** ([#745](https://github.com/amiable-dev/llm-council/issues/745)). Four were wrong names for real variables (`RUBRIC_SCORING_ENABLED`, `SAFETY_GATE_ENABLED`, `BIAS_AUDIT_ENABLED`, `BIAS_PERSISTENCE_ENABLED`), `LLM_COUNCIL_SHADOW_SAMPLE_RATE` is really `LLM_COUNCIL_SHADOW_SAMPLING_RATE`, and ten (rubric weights, safety score cap, bias thresholds, consent level, store path) can only be set in `llm_council.yaml`. The README now shows the working name or YAML for each, and the docs check covers names inside code blocks. If you set any of the old names, they never had an effect.
- **Verify and the council gate no longer lose a very large file to a 10-second hang** ([#746](https://github.com/amiable-dev/llm-council/issues/746)). Fetching a file far larger than the read limit, in practice `CHANGELOG.md`, stalled for 10 seconds on Python 3.12 and earlier and then reached the council as `[Error: git show ... hung]` instead of its truncated content. The fetch stopped reading the file once it had enough, and on those Python versions that left the wait for `git` to exit blocked on a process that had already exited. The log message blamed stderr; the cause was stdout.

## [0.53.1] - 2026-11-13

**Security release: webhook destinations are now restricted.** Upgrade if you run `llm-council serve` anywhere other callers can reach it. Two behaviour changes come with the fix; both are listed below.

### Security

- **Webhook destinations are now restricted (SSRF, [GHSA-r7rh-j9cj-h9hh](https://github.com/amiable-dev/llm-council/security/advisories/GHSA-r7rh-j9cj-h9hh), CWE-918).** `POST /v1/council/run` sent a webhook to whatever `webhook_url` the caller supplied. Any `https` URL was accepted, as was plain `http` to `localhost`, so a caller could make the server POST to its own loopback services, open TLS connections to private hosts, and learn whether a loopback port was open from the response time. On a server without `LLM_COUNCIL_API_TOKEN` this needed no credentials. Affects every release since the HTTP API gained webhooks in 0.14.0. Reported by @ogzerber.
  - The server now resolves the webhook host and refuses loopback, private, link-local and metadata addresses, however the URL is spelled. It connects to the address it checked, so a second DNS answer cannot differ, and it does not follow redirects. A refused destination causes no connection and no retries.
  - **Behaviour change:** a server without `LLM_COUNCIL_API_TOKEN` now answers `403` to any request carrying `webhook_url`.
  - **Behaviour change:** plain `http://localhost` webhooks are no longer allowed by default.
  - New `LLM_COUNCIL_WEBHOOK_ALLOWED_HOSTS` (comma-separated `host` or `host:port`) is the operator's exception to all of the above, for destinations such as a local n8n.

## [0.53.0] - 2026-09-29

**Verify stops running out of time in synthesis, and each tier gets its own chairman.** Balanced and high verifies kept returning `unclear(infra_failure)` on deliberations that had finished. Three causes, fixed together:
- every tier synthesised with `claude-opus-5` (about 188s median), because the per-tier chairman ADR-022 defined was never read (#725);
- stage 3 was capped at the per-model budget instead of getting the rest of the deadline (#686);
- the advice after a timeout said to retry at a faster tier, which has less time, not more (#597).

**Behaviour change:** with no chairman configured, `quick`/`balanced`/`high` now synthesise with `claude-haiku-4.5`/`claude-sonnet-5`/`gpt-5.6-sol`. `LLM_COUNCIL_CHAIRMAN=anthropic/claude-opus-5` restores the previous single chairman.

`verification/api.py` is also split so the council can review it, and a new test keeps every source file under the review cap (#720).

### Fixed

- **A starved verify told you to retry at a faster tier, which makes it worse** ([#597](https://github.com/amiable-dev/llm-council/issues/597)). A lower tier has a shorter deadline, so re-running the same or a lower tier during a slow-provider window starves the chairman harder; the timeout rationale said "Consider using a faster tier". It now says to retry higher, and the response carries a machine-readable `retry_hint` (`action`, `suggested_tier`, `reason`, `message`) whenever the run ran out of time: when the global deadline fired, or when the chairman call hit its own timeout, which is reported as `infra_failure` but is starvation. A genuine infra failure gets no hint. At `reasoning` the hint is to reduce scope. The hint is advice only; nothing re-runs automatically.
- **Verify's chairman gets the rest of the deadline, not the per-model budget** ([#686](https://github.com/amiable-dev/llm-council/issues/686)). Stage 3 was capped at the tier's per-model timeout, 45s on balanced and 90s on high, while the configured chairman averages about 204s. So a deliberation whose stages 1 and 2 had completed came back `unclear(infra_failure)`, and only a re-run at `reasoning` could rescue it. That cap bounds the slowest of several parallel members in stages 1 and 2. Stage 3 is one call, and it now gets all the time left before the global deadline, as ADR-040 specified, less a short tail (the smaller of 5s and 5%) so its own timeout fires before the global one. The global deadlines (balanced 180s, high 360s) and the `MCP_TIMEOUT` guidance are unchanged. This alone would have left balanced marginal (about 90s left for a chairman averaging over 180s); #725 below is what fixes it, by giving balanced its own faster chairman.

### Changed

- **Each tier now synthesises with its own chairman** ([#725](https://github.com/amiable-dev/llm-council/issues/725)). **This changes which model synthesises on every install that has not set a chairman.** ADR-022 gave each tier an aggregator sized to its budget, but nothing read it, so every tier used `anthropic/claude-opus-5` (about 188s median). That is why balanced and high verifies ran out of time in synthesis (#686). With `council.chairman` and `LLM_COUNCIL_CHAIRMAN` unset, the chairman is now:
  - `quick`: `anthropic/claude-haiku-4.5`
  - `balanced`: `anthropic/claude-sonnet-5`
  - `high`: `openai/gpt-5.6-sol`
  - `reasoning` and `frontier`: `anthropic/claude-opus-5` (unchanged)
  - where no tier is known, the default tier's (`high`, so `gpt-5.6-sol`): `/v1/council/run`, the health check's chairman probe, and the exported `llm_council.CHAIRMAN_MODEL`.

  To keep the old behaviour, set `LLM_COUNCIL_CHAIRMAN=anthropic/claude-opus-5`; a configured chairman applies to every tier. `council.chairman` now defaults to unset rather than to a model name.

- **Source files stay small enough for the council to review** ([#720](https://github.com/amiable-dev/llm-council/issues/720)). Verify caps input at 50K characters, so a larger file cannot be reviewed; a diff passed as evidence is not accepted in its place. A new test holds every source file to 40K, with the five files already over it grandfathered at their current size as a ceiling that can only fall. `verification/api.py` (55K) is split into `api.py`, `pipeline.py` and `prompt.py` with no behaviour change; imports from `verification.api` keep working, and test patches now target the module that consumes the name.

## [0.52.0] - 2026-09-28

**The gate reviews code again, and the privacy controls hold.** The required quality gate had been reviewing an empty prompt on every PR, because the subject of a merge commit resolved to nothing; it now reviews the change, and a verify with nothing to review stops before any model call (`gate` exits 3). Stage 2 survives malformed reviewer output instead of crashing a completed run. On security: the API token is compared in constant time, query hashing never falls back to a published key, a negated approval ("NOT APPROVED") no longer reads as PASS, and bias persistence honours consent `OFF`, fails closed, and keeps its store and key private. Hashes made under the old default key will not match new ones.

### Changed

- **skills-telemetry is decoupled from council's CI.** The v0.51.0 contract drift check ran `uvx stdtel-conform` as a job in the required `ci.yml`, so every PR depended on another project's package being published and reachable. It now lives in an advisory `external-contract.yml` (manual, weekly, and on PRs that touch the emitter; every job `continue-on-error`). Council's own self-contained allowlist test remains the gate, and a new test fails if any workflow can fail a build on `stdtel` or if council declares or imports it. skills-telemetry is an optional consumer of council's spans, never a dependency.

### Fixed

- **A negated approval read as PASS on the legacy verdict path** ([#630](https://github.com/amiable-dev/llm-council/issues/630)). "NOT RECOMMENDED" counted as both approve and reject, which the ticket reported. Worse: "NOT APPROVED", "NOT ACCEPTED" and "NOT PASS" matched only the approve patterns, so a rejection came out as **PASS at 0.80 confidence**. Approval words preceded by NOT are now rejections, and whitespace is collapsed before matching. The structured-findings path was never affected.
- **A provider's `content: null` crashed verify after stage 1 had completed** ([#709](https://github.com/amiable-dev/llm-council/issues/709)). Observed live on 2026-09-28: all four stage-1 answers were in, then the run died with `'NoneType' object has no attribute 'lower'`, reported as UNCLEAR with no reason. Stage 2 read `content` with `.get("content", "")`, whose default does not apply to a stored None. Every provider-result read in the stages now uses `or ""`, and a reviewer that returned nothing is recorded as an abstention. Tested end to end through stage 2 on both the batch and incremental paths.
- **A stage-2 entry with `parsed_ranking: None` raised in six places** ([#680](https://github.com/amiable-dev/llm-council/issues/680)): the aggregate, dissent (three sites), bias audit and the HTTP council path all read it with `.get("parsed_ranking", {})`. One helper, `parsed_ranking_of`, now serves them all, and an AST test fails if the dict-default form returns. Dissent also coerces every score through the same sanitiser as the aggregate. A string, list, `"N/A"`, bool or NaN score used to crash its median/stdev statistics, and an empty reply is now recorded as an abstention rather than a silent empty ballot.
- **Raw scores reached the aggregate's sort key unguarded** ([#679](https://github.com/amiable-dev/llm-council/issues/679)): a bool scored 0.1, NaN poisoned the ordering, and nothing clamped to [0, 1]. They now go through the same coercion as every other score. `_coerce_score` itself now maps `"nan"`/`"inf"` to sort-last, since NaN in a sort key makes the order depend on comparison order.
- **The required quality gate reviewed no code, on every PR** ([#704](https://github.com/amiable-dev/llm-council/issues/704)). With no file paths, verify discovers its subject with `git diff-tree -r <sha>`, and **`diff-tree` prints nothing for a merge commit**, which is what `github.sha` is on a `pull_request` event. So the gate sent the council an empty prompt. The council declined to invent findings every time, and the gate turned that refusal into a coin flip: three passes and a fail over the same nothing. Discovery now diffs against the first parent (`<sha>^1 <sha>`), which for a PR merge commit is exactly the PR's changes. The ticket proposed passing the PR head instead; that would have reviewed only the PR's last commit.
- **A verify that resolves nothing to review stops before any model is called** ([#704](https://github.com/amiable-dev/llm-council/issues/704)). It returns `error: no_reviewable_content` with the coverage receipt and what was omitted, and `llm-council gate` exits **3**, which `llm-council-action` maps to an error. Exit 2 would not do: the action turns UNCLEAR into a passing check. An explicit `target_paths=[]` (evidence-only review) is unaffected.
- The gate's text output now lists **Files reviewed** and what was omitted, so a CI step summary shows the subject of the verdict.
- `council-gate.yml` installs `version: latest`. The action's default pin had rotted at 0.45.0, so no gate fix could reach the gate.

### Security

- **The HTTP API token is compared in constant time** ([#656](https://github.com/amiable-dev/llm-council/issues/656)). `verify_token` used `!=`, which stops at the first differing byte: the textbook timing side channel. It now uses `hmac.compare_digest` on UTF-8 bytes, like the webhook signature check already did, so a non-ASCII token is a 401 rather than a 500.
- **Bias consent `OFF` is honoured, and consent fails closed** (found by the #715 gate). `ConsentLevel.OFF` is documented as "no telemetry or storage", but `persist_session_bias_data` checked only the persistence flag, so records were written anyway. An unreadable config or an unrecognised consent value used to resolve to `LOCAL_ONLY`, i.e. to storing; both now resolve to `OFF`. The bias store is created 0600 in a 0700 directory instead of following the umask, a store left 0644 by an earlier version is tightened to 0600 on the next write, and a store that is a symlink, a FIFO or another user's file is refused rather than written through (without blocking on a FIFO). A refused store or malformed stage-2 output now skips the bias write with a warning instead of raising out of `persist_session_bias_data`. The hash-secret file is refused if it is a symlink, not a regular file, not owned by the user, or readable or writable by anyone else (a chosen key re-enables the dictionary attack, and a readable one lets others confirm guesses); the checks run on the opened descriptor, not the name. An exposed key is refused, never silently replaced — delete it to have a new one generated. A key shorter than 16 characters is refused whether configured or persisted, and an empty secret file is regenerated. A non-object JSONL line or a malformed score no longer crashes the store. Remaining findings are tracked in #716.
- **Query hashing no longer falls back to a published secret** ([#614](https://github.com/amiable-dev/llm-council/issues/614)). With `LLM_COUNCIL_HASH_SECRET` unset, RESEARCH-consent query hashes were keyed by a default string printed in the docs, so anyone holding the bias store could confirm whether a guessed query was in it. The fallback is now a random per-install secret, created once with mode 0600 beside the bias store (`LLM_COUNCIL_HASH_SECRET_FILE` to relocate it). If it cannot be created, hashing is skipped rather than done with a known key. The dead module-level `BIAS_HASH_SECRET` is removed. Hashes made under the old default will not match new ones; they were never private.

## [0.51.0] - 2026-09-28

**External spend telemetry, turned on properly.** skills-telemetry published contract v2 with cost provenance, and adopting it found that v0.50.0's central promise, that an estimate never leaves the process as a bill, held only in tests. This release makes it hold on real runs, adopts v2, and adds the CI check that keeps council and the contract in step. It is the prerequisite for setting `OTEL_EXPORTER_OTLP_ENDPOINT` anywhere.

### Fixed

- **The rule that an estimate never leaves as a bill held only in tests** ([#707](https://github.com/amiable-dev/llm-council/issues/707)). ADR-056's emitter decided whether a cost was provider-reported by reading `cost_source` and `cost_estimated_usd` off the usage `total`. `_build_usage_summary` only ever put those keys on the per-model buckets, so on every real consult and verify the guard read keys that were not there, and a registry estimate would have gone out as `std.external.cost_usd`. It never leaked, because no endpoint was configured anywhere. The same gap meant #694's "(incl. ~$X estimated)" disclosure appeared in its unit test and on no actual run. The total now carries `cost_source`, `cost_sources`, `cost_estimated_usd` and `cost_incomplete`, and the new tests build every usage summary through the real aggregators rather than by hand.

- **`std.external.requests` counts calls, not models** ([#707](https://github.com/amiable-dev/llm-council/issues/707)). It was `len(by_model)`, so a council whose four members each answered, reviewed, and one of them synthesised reported 4 requests for 9 calls. The usage aggregate now counts calls.
- **A malformed provider cost is unobserved, not a measured zero** ([#707](https://github.com/amiable-dev/llm-council/issues/707)). A string, NaN, bool or negative `cost` was coerced to 0 while still marking the run's cost as known, so it would have gone out as a provider-reported $0.00. Cache-token counts now go through the same coercion as the primary counts; a string count used to raise inside a run that had already been billed.

### Changed

- **External spend telemetry adopts the skills-telemetry contract v2** ([#707](https://github.com/amiable-dev/llm-council/issues/707), `stdtel` 0.5.0). Spans now carry `std.external.cost_source` (`provider` or `local`) beside an observed `cost_usd`, and a registry estimate in its own `std.external.cost_estimated_usd`, so estimate-only and mixed runs report what they know instead of dropping it. A mixed run's `cost_usd` is the observed part only. An incomplete total, where some call reported no cost and had no registry price, sends no cost attributes at all, because v2 cannot mark either amount as a lower bound. A new CI job diffs the allowlist against `stdtel-conform --print-contract` and runs the checker on spans council builds; council's own longhand test remains the gate.
- **Operator note:** under Claude Code, `OTEL_EXPORTER_OTLP_ENDPOINT` must be set in the llm-council MCP server's `env` block. A shell export is removed before the server starts.

## [0.50.0] - 2026-09-24

**Council can now account for what it spends.** Before this release the expensive path left no local record at all, the test suite was polluting the record that did exist, the one cost fallback was unreachable, and nothing reported spend outward. Five issues, and a single thread running through them: **a value that was never measured must never be written as a zero, because a zero is a measurement.** That rule had to be stated at four separate layers before it held — the record, the reader, the aggregate, and the external span.

The council gate earned its place here. It failed three of these PRs across ten review rounds and found a real defect in every one, including several claims in comments and commit messages that the code did not actually satisfy.

### Added

- **Council spend is reportable as OpenTelemetry spans** ([#695](https://github.com/amiable-dev/llm-council/issues/695), [ADR-056](docs/adr/ADR-056-external-spend-telemetry.md)). One `std.artefact.activation` span per run, conforming to the `skills-telemetry` ADR-010 `external` artefact contract, so agent spend can be attributed to the work that caused it — the harness sees that a command ran, not what it cost, and only the spending process knows.

  **Opt-in and inert by default.** With no `OTEL_EXPORTER_OTLP_ENDPOINT` there is no exporter, no network call, no added latency, and the OpenTelemetry SDK is never imported. Needs the new `otel` extra. Verified against the upstream checker: `2 span(s) checked; 2 external; cost reported on 2 of 2 (100%)`.

  Three decisions worth knowing:

  - **Only provider-reported cost is emitted.** #694 lets council price a call from `registry.yaml` when a provider reports none. That figure is honest locally, where it sits beside its `cost_source` label — but the external contract has no provenance attribute, so an estimate arriving as `std.external.cost_usd` would be indistinguishable from a bill the moment a warehouse summed it.
  - **An unobserved cost omits the attribute.** Not zero, not null. The third layer in this release at which that rule has had to be stated.
  - **`council_health_check` reports telemetry absence with a reason.** A no-op emit path is right; silence is not — without it, a council with no extra installed is indistinguishable from a council that spent nothing, which is precisely the confusion #692 exists to end, reintroduced one layer down.

  The published attribute allowlist lives in one constant, compared **longhand and in both directions** against the contract in `tests/test_issue695_external_spend.py`. An attribute outside the published set is dropped *silently* downstream, so a rename on either side produces a column of nulls rather than an error — and a test comparing the constant against itself would pass straight through that. `stdtel-conform` is wired in as a second opinion, not as the gate: if it is missing, lagging or wrong, council's own test must still fail correctly.



- **The consult path now writes a performance record** ([#692](https://github.com/amiable-dev/llm-council/issues/692)). `performance_metrics.jsonl` had exactly one writer — the verify path. Every `consult`, the path an operator is actually billed for, left no local trace, so a recorded total could not be compared with a provider invoice and there was no way to tell "cheap" from "unrecorded". Both orchestrators now persist through a single helper, `council_usage.persist_council_performance`, so they cannot drift in what they record; the call sites are AST-pinned, because an absent call reads as correct code everywhere.

  **Partial and timed-out consults still record.** A run that was cut short still billed, and an unrecorded cost is a total that cannot be reconciled. This is a deliberate divergence from the verify path, which persists nothing on timeout.


- `docs/guides/performance-store.md` — what the store records, how to total cost from it correctly (a null cost is not a zero, and the two must not be summed together), and a copy-pasteable recipe for operators to strip historical `test/*` rows from their own file. **Council never rewrites this file** — no migration on upgrade, by design: it is a measurement record and the only copy.

### Changed

- **Performance-record schema 1.1.0: `borda_score`, `latency_ms` and `parse_success` are nullable**, joining `cost_usd`. One rule behind all three — a value that was never measured must not be written as a zero, because a zero is itself a measurement. `borda_score: 0.0` says "peer review ranked this model last"; `latency_ms: 0` says "it answered instantly". Recording a partial run as a pile of zero-scored models would have poisoned the performance index that decides which models get selected next, and a zero latency would have dragged the p50/p95 percentiles that decide whether a model fits its tier's time budget.

  Both aggregation sites skip nulls rather than averaging them in — the same treatment `mean_cost_usd` already had. The second site was found by the mypy ratchet, not by the tests.

  `parse_success` became tri-state for the same reason, and the council gate is what caught it: recording unranked models meant every model peer review never reached was being written as `parse_success: True`, inflating the reliability metric with models that never had the chance to parse anything. `parse_success_rate` now divides by the records that carry the signal, not by all of them.

  `from_jsonl_line` no longer defaults these fields to `0`/`0.0`/`True` on read. Writing nullable fields and then resurrecting zeros on the way back in would have undone the change at the first read.

  Readers of an existing 1.0.0 file are unaffected: those records simply never carry a null in these fields.

- **`cost_incomplete` on usage buckets.** `cost_known` means "at least one call reported a cost", so a session mixing reported and unreported calls recorded a *partial sum* that read as a measurement — a lower bound presented as a total, which is precisely what invoice reconciliation must not do. The new flag marks any bucket where at least one call reported nothing.

- Token aggregation coerces provider-supplied counts rather than trusting them. This runs on the deliberation path, outside the soft-fail wrapper around persistence, so a provider returning `null` or a string for a token count could have raised and failed a consult that had already completed and already been billed.

- **The performance index now admits what it does not know.** `ModelPerformanceIndex.p50_latency_ms`, `p95_latency_ms` and `parse_success_rate` are `Optional`, joining `mean_cost_usd`. Making the *record* nullable was only half the job: the aggregation layer was quietly putting the fabrications back — an empty latency sample returned a p50 of `0` ("answered instantly") and a parse-success rate with no evidence behind it returned a confident `1.0`.

- **Confidence is computed from records that carry a quality signal**, not from the raw row count. Once consult began recording models peer review never reached, `len(records)` could carry a model to MODERATE or HIGH confidence — and past the ADR-029 graduation gate — on rows containing no usable signal. The `get_all_model_scores` eligibility gate counts scored records for the same reason: nine unranked rows plus one ranked row used to clear it and route selection on a single observation.

- **Tier defaults refreshed against the live catalogue** ([#696](https://github.com/amiable-dev/llm-council/issues/696)), checked 2026-09-24 against 458 live models. All 20 pool members still resolve. **Four had fallen behind price cuts, by up to 186%** — `deepseek-v4.1-flash` completion was registered at 0.0012 against a live 0.00042, `deepseek-v4-pro-0813` prompt at 0.00119 against 0.000462, `glm-5.3` 67% over, `deepseek-v4-flash` 21% under. That mattered more this week than last: #694 has just made the registry the cost *fallback*, and ADR-049 D3 prices cache classes from the same table, so a stale price is a **wrong** cost rather than a missing one — and wrong numbers get summed while missing ones get noticed. Two context windows corrected alongside.

  Four flagship successors of models already on a council — `claude-opus-5.5`, `gpt-6-sol`, `gpt-6-sol-pro`, `grok-4.7` — are registered and added to `frontier` on ADVISORY voting (ADR-027/029). `:batch` variants excluded: different latency semantics.

  **Nothing is promoted out of `frontier`**, and `default_pools.yaml` now says why: ADR-029 wants ≥30 days and ≥100 sessions, and the 2026-09-18 intake is six days old. The standing "swap the preview when a stable Gemini 3.x Pro lands" note is answered in writing — there still is not one; the only non-preview 3.x Pro in the catalogue is an image model.

- `POST /v1/council/run` records `latency_ms: null`, because `run_full_council` does not measure per-model latency — its stage-1 helper returns only `{model, response}`. Writing a 0 there would have been a fabricated measurement in the field the tier budgets are built from.

### Fixed

- **Cost capture had no fallback, and the gateway path discarded it** ([#694](https://github.com/amiable-dev/llm-council/issues/694)). Coverage read as 100% only because OpenRouter volunteers `usage.cost` and the default path copied it through.

  `gateway/openrouter.py` and `gateway/requesty.py` already stamp `cost_usd` and `cost_source` via `CostResolver`, and **three** hand-written copies of the usage mapping in `gateway_adapter.py` then threw them away — including the one on `query_models_parallel`, the path stages 1 and 2 actually use. So the only path *with* a registry fallback was the only path reporting no cost: turning `gateways.enabled` on would have silently zeroed cost coverage and the ADR-049 cache-hit counter together. The three copies are now one `_usage_to_dict`, with an AST test that fails if a fourth appears.

  On the default path, a provider omitting the cost left every model in the session null — the observed all-or-nothing shape: 2,698 sessions entirely null, 846 entirely known, **zero mixed**. `CostResolver`'s registry estimate already existed and was unreachable because it is only constructed on the gateway path; `resolve_missing_cost` reaches it, using the actual route and the canonical model id (`registry.yaml` is keyed by the canonical form, not the per-gateway rewrite).

  **Every cost now carries a provenance.** `provider`, `registry_estimate` or `local_zero`; disagreeing sources across one model's calls collapse to `mixed` rather than claiming either; the estimated portion is tracked separately as `cost_estimated_usd`; and `format_cost_summary` discloses it — `~$0.05 (incl. ~$0.04 estimated)`. A figure that cannot be told apart from a measurement is worse than no figure, because it gets summed with real ones.

  Provider figures are validated before being trusted: a bool, a negative, a NaN or a string is no longer stamped `cost_source: provider` but falls through to the *labelled* estimate. Provider ground truth still wins, including a reported `0.0` — that is a measurement of a free or fully cached call.

  **Not implemented, deliberately:** the ticket's suggestion to send an accounting flag asking OpenRouter to include usage. Per their current docs `usage: {include: true}` is "deprecated and has no effect… usage details are now always included automatically", so it would be a parameter the API ignores inside a payload the ADR-049 caching tests byte-compare. A test pins its absence. The real exposure is the non-OpenRouter routes, which the registry fallback covers.

- **The test suite no longer writes fixture records into the operator's real performance store** ([#693](https://github.com/amiable-dev/llm-council/issues/693)). `~/.llm-council/performance_metrics.jsonl` on a developer machine had accumulated **1,869 `test/model-a` rows out of 7,598** — about a quarter of the file — and it was ongoing, not historical: the newest was written minutes before this fix, by the red test run that proved the bug.

  The damage was not untidiness. Those rows carry `cost_usd: null`, so anyone totalling cost from the file saw roughly a third of rows missing one and concluded the cost pipeline was broken. It was not — every record from 2026-07-04 onward carries a cost, **2330 of 2330**, and the remaining nulls all predate cost capture. The fixtures made working code look faulty and sent the investigation at the wrong defect.

  Cause: `performance/integration.py` resolved both the store path and the enabled flag **at import time**, so `LLM_COUNCIL_PERFORMANCE_STORE` could not be set from a test — collection imports the module before any test body runs — and `get_tracker()` memoised a singleton built from that path. Seven `run_verification` tests reached the real persist through three layers without mentioning it.

  Resolution is now lazy: `resolve_store_path()` and `tracking_enabled()` read the environment per call, and `PERFORMANCE_STORE_PATH` / `PERFORMANCE_TRACKING_ENABLED` survive as optional overrides (default `None`) so the existing monkeypatch-by-name tests keep working. A blank env var falls back to the default rather than to a relative path, which would have scattered records through whatever directory the process started in.

### Testing

- `tests/conftest.py` gains an autouse `isolate_performance_store` fixture pointing every test at `tmp_path`, including the `get_tracker()` singleton reset — without which a tracker built before the fixture keeps the old path for the rest of the session.
- `tests/test_issue693_store_isolation.py` fails if the resolved store path is ever under the real `HOME`. The fixture is a convention; the guard is the invariant. Verified end to end by checksumming the real store either side of a full 3,794-test run: byte-identical.

## [0.49.0] - 2026-09-18

**The tier pools now have one definition, and it ships.** v0.48.0's release notes described pool changes that never reached anybody who installed from PyPI. This makes those notes true, and makes the class of failure unrepresentable.

### Fixed

- **Tier pools were defined three times; a model refresh updated one of them** ([#690](https://github.com/amiable-dev/llm-council/issues/690)). The copies were `llm_council.yaml` (**not in the wheel**), `unified_config.TierConfig.ensure_default_pools`, and `tier_contract._DEFAULT_TIER_MODEL_POOLS`. [#685](https://github.com/amiable-dev/llm-council/issues/685) edited only the unpackaged one, so every install kept the August catalogue while the changelog said otherwise:

  - `openai/gpt-5.6-luna` stayed in `quick` at a measured 35.3 s against a 30 s budget;
  - `google/gemini-3.1-pro-preview` stayed in `high` and `reasoning`, against the ADR-027 rule that previews audition in `frontier`;
  - `frontier` never received the four 2026-09 flagships it was registered to audition.

  **If you install from PyPI, your default councils change with this release** — to the pools v0.48.0 described. If you already keep your own `llm_council.yaml`, nothing changes: a tier you declare still wins.

- **`CouncilConfig.models` was a fourth copy**, still naming the preview model. It now derives from the `high` pool. This is more than cosmetic: `LLM_COUNCIL_MODELS` is what the **tier-agnostic** entry points use — `POST /v1/council/run` and library `run_full_council()` — so **the default council for the HTTP endpoint changes** from `[gpt-5.6-sol, gemini-3.1-pro-preview, claude-opus-5, deepseek-v4-pro-0813]` to `[gpt-5.6-sol, claude-opus-5, deepseek-v4-pro-0813, z-ai/glm-5.3]`, matching what MCP consults at `high` have run since v0.48.0. Set `LLM_COUNCIL_MODELS` explicitly to keep the old set. It also silences the `config_warnings` entry `council_health_check` emitted on every clean install — a drift detector that fires by default is one people learn to ignore.

  Known limitation: the default reads the `high` pool via `TierConfig`'s class default, not a user's `tiers.default`. If you set `tiers.default: balanced` you still get the `high` pool here, and still get the health-check warning. That was true before this change too; the fix belongs at the parent config validator.

- **`TIER_AGGREGATORS["quick"]` was `gpt-5.6-luna`**, commented "Speed-matched" while exceeding `quick`'s own 30 s budget — the same defect as the pool entry, in a different dict forty lines away, and missed because a pool review looks at pools. Now `anthropic/claude-haiku-4.5` (15.1 s).

### Added

- **`src/llm_council/models/default_pools.yaml`** — the single source of truth for tier pools, packaged alongside `registry.yaml` so it travels in the wheel. `default_pools.py` loads it; a missing or malformed file raises `DefaultPoolsError` rather than degrading to a partial council, because pool membership decides who deliberates and what it costs.

  The loader also enforces that **all five tiers are present and no unknown tier is declared** — a packaged file that lost a tier would otherwise load cleanly and produce a partial configuration, and a wheel does not run the test suite. The tier names themselves become a shared `TIER_NAMES` constant that `unified_config.TierConfig.validate_tier_name` imports instead of restating: a second list of tier names drifts exactly the way the second list of models did, one axis up.

  The loader validates structurally, and one of those checks is there because the council gate caught it on this very module: `isinstance(models, list)` is load-bearing, not redundant with the element check next to it. A `str` is an iterable of one-character `str`s, so a scalar `models: gpt-4` satisfied `all(isinstance(m, str) for m in models)` and expanded to `['g','p','t','-','4']` — a silently bogus council, in the module written to make silently bogus councils impossible. It also rejects a non-mapping root, blank or duplicate model ids, and a missing or non-positive `timeout_seconds`, and normalises `OSError`/`UnicodeDecodeError` into `DefaultPoolsError` so the documented error contract is actually true.

### Changed

- **The repo's `llm_council.yaml` no longer declares `tiers.pools`.** This project now runs the packaged defaults unmodified, so it dogfoods what it publishes instead of shadowing it. Per-tier overrides work exactly as before for everyone else: declare the tiers you want to change, omit the rest.

  Two deltas for this repo specifically, both from dropping the shadow: `quick` now uses `peer_review: lightweight` (the packaged default, which its declared pool had been suppressing by omission), and `frontier` loses `allow_preview`/`allow_beta` — keys `TierPoolConfig` has never had a field for and has always discarded, so nothing reads them either way. The pool membership and every `timeout_seconds` are unchanged.
- `docs/getting-started/configuration.md` gains a **Default model pools** section: where the defaults live, how to read the pool a tier will actually use, that overriding is per tier, and the two rules the defaults follow (every member must fit the tier's timeout; new and preview models audition in `frontier`). It also corrects the precedence: a run picks explicit models > the tier's pool > `LLM_COUNCIL_MODELS`, so `LLM_COUNCIL_MODELS` is a fallback, **not** a tier override.

### Testing

- `tests/test_issue690_pool_single_source.py` asserts that one definition exists, that it resolves as package data, that all three former copies derive from it, and — the load-bearing one — an **AST check that a literal model list cannot come back** into either pool definition or into `CouncilConfig.models`. Equality between copies only detects drift that already happened; this detects the fourth copy.
- `tests/test_tier_pool_hygiene.py` now reads the **packaged** file. Every invariant in it was real and every one was unenforced on the path users take, because it parsed the one copy that happened to be correct.
- `tests/test_tier_model_pools.py` no longer pastes the `high` pool out in full — that pin was itself a transcription of the pools, and would have stayed green against a stale wheel. It asserts the catalogue decisions instead, each naming why it holds.
- The loader's rejection paths are covered as tests rather than as a one-off script: fifteen malformed-document cases (scalar `models` among them), an unreadable file, a directory in the file's place, non-UTF-8 bytes, a missing file, and mutation isolation for both accessors.
- All the above were mutation-checked: each invariant was confirmed to fail when its specific defect is reintroduced, including the false-positive case (`chairman` and `normalizer_model` are legitimate single-model settings and must not trip the AST rule).


## [0.48.0] - 2026-09-18

**New flagship models enter by audition, not by assertion.** Follow-up to v0.47.0's pool refresh, which deliberately left the 2026-09 releases out until they had metadata to be scored against.

### Added

- **Four flagship models registered** from the live OpenRouter catalogue, with per-1K pricing and cache classes so ADR-049 D3 can price cache reads: `anthropic/claude-fable-5.1` (1.00M ctx), `openai/gpt-6-astra` (1.05M), `google/gemini-3.8-flash` (1.05M), `deepseek/deepseek-v4.1-flash` (1.05M).
- **All four audition in `frontier`** (ADR-027/029): ADVISORY voting — scored and recorded, **zero weight in consensus** — until real sessions promote them. No newly-registered model entered a default tier: `balanced`, `high` and `reasoning` resolve to exactly the same members as before, `quick` changes only as noted below, and `frontier` now scores the newcomers on merit.

  A pool entry claims a model may sit on a council; `registry.yaml` is what lets `select_tier_models` **score** that claim. Without an entry, selection falls through to `static_pool[:count]` — chosen by list position, with no context or cost filtering. Metadata first, then the sanctioned entry path.

### Changed

- **`openai/gpt-5.6-luna` removed from the `quick` pool.** It measures 35.3 s against that tier's 30 s budget — over the budget of the tier whose entire purpose is speed. It remains in `balanced`, where 35.3 s fits the 90 s budget comfortably. Surfaced by making the budget invariant honest (see below).

### Testing

- `tests/test_tier_pool_hygiene.py` pins pool invariants **derived from the config**, never enumerated: registry coverage, metadata and pricing plausibility, per-tier latency budgets across every pool member, provider diversity, and the audition rule that keeps preview or unmeasured models out of default tiers. Tracked debt (the #686 chairman-latency violation) must remain a *live* violation or the waiver fails.

  This module took four council-gate rounds, each rejecting a version of the same defect — an invariant that looked derived but could not fail: a budget check that sliced the list prefix while the slow model sat third; a hardcoded tier list that let a new *tier* escape every tier rule; a waiver that checked only pool membership; and a preview marker that could never match the canonical `vendor/model:free` form. The invariants are now mutation-checked rather than assumed. Remaining gaps are filed as [#687](https://github.com/amiable-dev/llm-council/issues/687) and [#688](https://github.com/amiable-dev/llm-council/issues/688).


## [0.47.0] - 2026-09-18

**The coverage clamp becomes the default, and a silent ranking bug gets pulled out by the root.** ADR-053's rollout finishes here. Along the way, an investigation into why the ADR-044 depth telemetry was unusable found one expression corrupting three different things — including a path that could fail a completed deliberation outright.

### Changed

> [!IMPORTANT]
> **The coverage clamp is now the default ([#557](https://github.com/amiable-dev/llm-council/issues/557)).** A `verify`/`gate` `pass` over a changed-or-explicitly-named file the council did **not** review now returns `unclear(incomplete_coverage)` instead of `pass`, and `llm-council gate` **refuses** an explicit `LLM_COUNCIL_COVERAGE_POLICY=warn` (post-flip that means "ignore coverage", which is a foot-gun rather than the pre-clamp status quo).
>
> **Migration:** set `LLM_COUNCIL_COVERAGE_POLICY=warn` to restore receipt-only behaviour. Expected omissions (`binary`, `generated`, `vendored`, `too_large`, `ignored`, `noise`) are acknowledged and never clamp; the clamp fires only on the surprising residue (`not_found`, `truncated`, `denied_secret`, plus `non-text` for anyone who opted back into `allowlist` file selection).
>
> **One case deserves explicit notice:** an omission whose origin is `explicit` — a path *you named* — clamps regardless of reason, including acknowledged ones. Naming a path is a caller contract, so a `binary` you asked for by name still clamps. This behaviour pre-existed but is newly reachable by default.
>
> Both gating conditions were met before flipping: ≥2 minor releases' notice (0.41–0.46), and a telemetry review. Every real verify transcript carrying a coverage receipt was replayed through the actual clamp function — 30 receipts, 11 of them `pass`, **zero omissions of any kind**, so the flip changes 0 runs on the observed corpus. That measures prevalence, not classification accuracy: the guarantee is prospective.

- **Default model pools refreshed** against the live OpenRouter catalogue (445 models) and this deployment's own recorded performance index. `google/gemini-3.1-pro-preview` is out of the `high` and `reasoning` pools: ADR-027 makes **frontier** the entry path for preview models (ADVISORY voting + audition gating), so a preview sitting in a default tier bypassed that machinery — and it was also the most expensive member per run. Replaced with measured, registry-known members (`z-ai/glm-5.3`, `deepseek/deepseek-v4-pro-0813`), which keeps both pools at four and cuts `high`'s per-run cost by roughly a third. No stale model ids were found.

### Fixed

- **A model that received no ranking votes could fail an entire council run ([#677](https://github.com/amiable-dev/llm-council/issues/677)).** `calculate_aggregate_rankings` emits `average_position: None` for zero-vote candidates (ADR-027 keeps them in the aggregate). Two consumers coalesced it with `r.get("average_position", r.get("borda_score", 0.0))` — which returns the **stored `None`**, because `.get`'s default never fires for a present-but-`None` key (the [#594](https://github.com/amiable-dev/llm-council/issues/594) bug class). CSS then did ordering maths on `None`. On the HTTP path `run_full_council` fed that straight into `calculate_quality_metrics` with **no guard at either end**, so a *completed* deliberation raised `TypeError` and failed the request; quality metrics default on. Annotation now never fails a run, matching cost accounting and PostHog emission.
- **Ballots are sanitised at source ([#677](https://github.com/amiable-dev/llm-council/issues/677)).** Borda positions were derived from the raw, model-emitted ranking list. Measured in a three-candidate council: unknown labels **consumed positions**, so a valid label at index ≥ N scored `borda = -1.0` — outside the documented `[0,1]` range — with `average_position = 5.0`; one reviewer repeating a label registered `vote_count = 3`; and an unhashable label raised `TypeError` (the [#657](https://github.com/amiable-dev/llm-council/issues/657) crash class). Now: known labels only, first occurrence only, positions renumbered over survivors, unhashable entries skipped — applied before both the Borda loop and the shadow-vote block.
- Ranking order is deterministic for fully tied aggregates (previously hash-order dependent, making any downstream winner nondeterministic across runs).
- A last-place `borda_score` of `0.0` no longer sorts among *unranked* candidates (`or -999` treated a legitimate zero as missing).
- `LLM_COUNCIL_COVERAGE_ACK_REASONS` is now case-insensitive — `"Binary"` silently failed to acknowledge `binary`, which only became load-bearing with the clamp flip — and a malformed coverage receipt degrades instead of raising.
- `mkdocs-material` floor raised to 9.7.7 (DOM XSS in search suggestions, Dependabot alert #81). Docs extra only; the floor is package metadata, so it protects `llm-council-core[docs]` installs, not just this repo's lockfile.
- The env reference documented `LLM_COUNCIL_QUALITY_METRICS` as defaulting to `false`; it defaults to **`true`**. The wrong default is what made the crash above look unreachable.

### Added

- **Depth telemetry is diagnosable.** `.council/depth/decisions.jsonl` records gain `unavailable_reason` and `ranked_candidates`, so an unusable record says *why*, and a reading can distinguish "high consensus" from "high consensus among the 2 of 6 candidates anyone ranked". Before this release **96% of that corpus was unusable** (60% `signals_unavailable`, 22% `counterfactual_unavailable`, 0 savings candidates) — all of it the `None` bug above. The pre-fix corpus is not comparable; [#623](https://github.com/amiable-dev/llm-council/issues/623)'s evidence count restarts here.
- `tests/test_tier_pool_hygiene.py` pins pool invariants rather than picks: multi-provider panels, no preview models outside `frontier`, and every measured selected model inside its own tier's latency budget.


## [0.46.0] - 2026-08-27

**Honest degradation.** A v0.45.1 field report showed `consult_council` handing back one surviving model's raw response under a heading claiming a chairman synthesis, with the shortfall as a footnote ([#660](https://github.com/amiable-dev/llm-council/issues/660)). This release makes every degraded result say so — in the heading, above the content, and in a machine-readable status block — gives callers `on_partial` to refuse a partial council outright, and makes `council_health_check` probe the chairman by default so `ready: true` means something. Two defects found while reviewing the follow-up ADR with the council ship alongside it, plus the mechanical tier of the type-debt burn-down.

### Added

- **`consult_council(on_partial=…)` lets a caller decide what an incomplete council does ([#660](https://github.com/amiable-dev/llm-council/issues/660))** — `"synthesise"` (default, today's behaviour), `"error"` (return a structured `council_incomplete` blob **instead of** an answer, with no synthesis text to accidentally act on), or `"return_raw"` (the surviving members' responses attributed individually, no chairman synthesis over the top). Honest labelling helps a human reading the output; it does nothing for an automated caller that will act on the text either way, and the models that drop out are the slowest — hence generally the strongest — so a short council is skewed rather than merely smaller. An unrecognised value is **rejected** with `invalid_on_partial` rather than silently defaulting: `confidence` does silently fall back to `high`, but doing that here would turn a typo'd strictness request into permissiveness.

### Changed

- **`council_health_check` now probes the chairman by default ([#660](https://github.com/amiable-dev/llm-council/issues/660))** — **`deep` defaults to `true`.** [#596](https://github.com/amiable-dev/llm-council/issues/596) added the probe but left it off, so the default check still did not exercise the component its own docstring calls "the single point of failure that turns an otherwise-successful run into a verdict-less one", and `ready: true` went on being a green light that did not predict the outcome. There is no way to make `ready` chairman-conditional without a chairman call, so the honest default is to make it. A new top-level `ready_scope` (`connectivity_only` | `chairman_probed`) sits beside `ready` — widened only once a probe has actually run, never derived from the `deep` argument, so a skipped probe cannot claim coverage it doesn't have. The chairman probe is skipped when general connectivity has already failed: it adds nothing then, and billing for a second failing call during an outage is the wrong move. **Migration:** the default health check now costs one extra small model call (~2-3s); pass `deep=false` for the previous behaviour.
- **`estimated_duration` is derived from each tier's configured budget ([#660](https://github.com/amiable-dev/llm-council/issues/660))** — it advertised "~60-90 seconds" for `high` while the same repo configures `tiers.pools.high.timeout_seconds: 180`, an estimate under half its own budget. It now reports the tier's server budget (honouring `LLM_COUNCIL_TIMEOUT_MULTIPLIER`) as an upper bound.
- The fallback's "best available response" is named for what it is: the first survivor in tier-pool order. Stage 2 never runs on that path, so no quality signal exists to rank by, and calling an arbitrary pick "best" misrepresented it.
- **Type debt: 92 → 71 mypy errors, with a ratchet so it cannot climb back ([#642](https://github.com/amiable-dev/llm-council/issues/642))** — the mechanical tier of that ticket's plan. `no_implicit_optional` codemod (PEP 484 implicit-Optional, 6 files), `types-PyYAML` added to dev deps (3 missing-stub errors), and six missing container annotations. Two of the fixed errors were real if small defects rather than annotation noise: `metadata/selection.py` annotated `_create_synthetic_model_info(...) -> "ModelInfo"` with the name never in scope, so the string annotation was silently unchecked rather than enforced; and `gateway/cost_resolver.py` guarded `self._pricing_lookup(...)` with `if self._pricing_lookup`, dead code since the constructor assigns `pricing_lookup or registry_pricing_lookup` — a guard that cannot fail reads as a handled `None` case that was never handled. `tests/test_issue642_type_debt_ratchet.py` fails if the count rises above the ceiling and warns (never fails) if it drops below, which makes the CI Type Check job — which runs `mypy … || echo` and is green whatever mypy says — effectively blocking at the current level while the remaining 71 are burned down. Remaining classes: `arg-type` 26, `assignment` 15, `dict-item` 6, `return-value` 5, `union-attr`/`override`/`index`/`attr-defined` 4 each, `call-overload` 2, `type-var` 1.

### Fixed

- **A degraded consult result is no longer presented with undegraded authority ([#660](https://github.com/amiable-dev/llm-council/issues/660))** — from a v0.45.1 field report: a `high`-tier `consult_council` run lost 2 of 4 models to timeout, one of them `anthropic/claude-opus-5`, which is *both* a council member and the chairman. The tool returned one surviving member's **raw response** under the heading `### Chairman's Synthesis` — wrong twice, since it was not a synthesis and the chairman is what failed — with the "2 of 4 models" disclosure appended below the content as a footnote. That disclosure also under-sells the problem: the models that time out are the slowest, which are generally the strongest reasoners, so a partial result is skewed toward the faster and weaker members rather than being a smaller random sample. Fixed on four fronts:
    - **The heading is now a function of the outcome** (`consult_render.py`). `### Chairman's Synthesis` is reserved for output the chairman actually produced; a stage-1-only fallback renders as `### Partial synthesis — N of M models, no peer review`, and a chairman-failed fallback as `### Single-model response from <model> — council incomplete (N/M), chairman unavailable`. Missing/unknown status renders as unknown rather than inheriting the success heading.
    - **Degradation is disclosed above the content it qualifies**, not after it.
    - **Every response carries a machine-readable `### Council Status` block** (`status`, `synthesis_type`, `models_responded`/`models_requested`, `peer_review`, `tier`, per-model failure reasons), emitted unconditionally so callers never have to detect degradation by parsing prose.
    - **The fallback chairman call is no longer tier-blind.** `quick_synthesis` used a hard-coded `timeout=15.0` for what is the *only* synthesis attempt on the global-timeout path, so a heavyweight chairman that had just exceeded a 90s stage-1 budget was asked again with 15s and near-certainly failed again — the fallback failed hardest in exactly the case it exists to rescue. It now takes the tier's per-model budget, with the call site AST-pinned (the #648 lesson: an omitted kwarg reads as correct code).
- **`include_dissent=true` is no longer a silent no-op in the default mode ([#660](https://github.com/amiable-dev/llm-council/issues/660))** — the council stored extracted dissent under `metadata["dissent"]` for `verdict_type="synthesis"`, but the MCP surface only ever rendered dissent inside the ADR-025b verdict block, which exists solely for `binary`/`tie_breaker`. So in the **default** verdict type the extraction ran and the result was thrown away. Dissent is now rendered, and when none is surfaced the response says why (no peer review vs no outlier reviewer) instead of omitting the section — an empty section and no section meant different things.
- **Evidence dispositions no longer vanish under structured findings ([#664](https://github.com/amiable-dev/llm-council/issues/664))** — with `LLM_COUNCIL_STRUCTURED_FINDINGS=true`, *every* ADR-042 evidence item came back `status: "parser_error"` and `council_confirmed: null`, even when the council had evaluated the evidence and its per-item reasoning was sitting in the response. The two features are structurally incompatible as written: structured findings (ADR-051) asks the chairman for one top-level JSON object, so the ADR-042 dispositions fence ends up nested inside that object's `rationale` **string**, where the newlines are the escape sequence `\n` rather than real newlines and the fence regex's mandatory `\n` never matches. `parse_evidence_dispositions` now looks in three places in order — a fence in the raw text (the pre-existing path, unchanged), an `evidence_dispositions` key on the top-level object, then a fence inside any of that object's decoded string values — each step soft-failing, so a genuinely absent block still reports `parser_error` rather than inventing one. Found while reviewing ADR-055 with the council; the hallucinated-id guard and every pre-existing parser behaviour are unchanged and test-pinned.

### Documentation

- **`verify`'s real deadline is published ([#663](https://github.com/amiable-dev/llm-council/issues/663))** — `run_verification` wraps the pipeline in `tier_deadline × VERIFICATION_TIMEOUT_MULTIPLIER (2.0)`, so a `reasoning` verify runs to **1200s**, not the 600s tier budget. The only `MCP_TIMEOUT` guidance in the docs lived in the `consult_council` section and quoted tier budgets, so a user following it set a client timeout at half what a verify can legitimately take — and a client-side kill returns no verdict, no transcript reference and no `unclear_reason`, making it indistinguishable from a hang. The verify guide now carries a per-tier deadline column and its own `MCP_TIMEOUT` numbers, and the consult guidance says it applies to consult. No behaviour change: the 2.0 multiplier was deliberate (raised from 1.5 so stage 3 isn't starved); the defect was never publishing the number to the people who configure around it.

### Not changed (tracked elsewhere)

- The chairman being a single point of failure with no dynamic fallback remains [#598](https://github.com/amiable-dev/llm-council/issues/598) (ADR-worthy). Field evidence and a new angle — the chairman is simultaneously a `high`-tier council member, so one timeout removes a member *and* the aggregator — are recorded there.
- The report's claim that per-model timeouts are not enforced independently did **not** reproduce: `openrouter.py` wraps each model call in its own `asyncio.wait_for` and `run_council_with_fallback` also enforces a global deadline. The sibling orchestrator does have that bug — [#653](https://github.com/amiable-dev/llm-council/issues/653).

## [0.45.1] - 2026-08-22

**Reasoning-tier consults get their synthesis back, plus the supply-chain hardening pass.** The headline fix ([#648](https://github.com/amiable-dev/llm-council/issues/648)) is a regression introduced by the 0.45.0 chairman change; the rest is code-scanning remediation and release-automation plumbing that landed after the 0.45.0 tag.

### Fixed

- **Consult-path Stage 2 and Stage 3 now get tier-aware timeouts ([#648](https://github.com/amiable-dev/llm-council/issues/648))** — both council orchestrators called `stage2_collect_rankings` and `stage3_synthesize_final` without a `timeout`, so peer review and chairman synthesis each ran at their own hard-coded 120s default no matter the tier, and `LLM_COUNCIL_TIMEOUT_MULTIPLIER` never reached either stage. Latent until the 0.45.0 chairman moved to `anthropic/claude-opus-5` ([#635](https://github.com/amiable-dev/llm-council/issues/635)), which reliably exceeds 120s on a substantial reasoning-tier synthesis: **every reasoning-tier consult lost its synthesis**, returning `"Error: Unable to generate final synthesis (timeout: Timeout after 120.0s)"` while all member responses, rankings, and dissent completed normally. Both stages now derive their budget from the tier's per-model timeout (`max(per_model, 120s)`), so reasoning tier gets 300s — 900s at `LLM_COUNCIL_TIMEOUT_MULTIPLIER=3`. ADR-040 fixed this same class of bug on the verify path ([#545](https://github.com/amiable-dev/llm-council/issues/545)); this brings the consult path into line. The 120s floor is deliberate: it guarantees no tier's stage budget can *shrink* (high tier's per-model budget is 90s, balanced's 45s), so quick/balanced/high behavior is unchanged at the default multiplier. `POST /v1/council/run` has no tier parameter and now sources its budgets from the high-tier contract it already assumes. **Migration:** none — no configuration changes, and the only behavior change at default settings is that reasoning-tier consults now complete.

### Security

- **Code-scanning remediation across the repo ([#649](https://github.com/amiable-dev/llm-council/pull/649), [#651](https://github.com/amiable-dev/llm-council/pull/651))** — CR/LF in log arguments is now collapsed before interpolation via a new `log_safety.safe_log()` helper (CWE-117 `py/log-injection`, 11 sites across `verification/file_ops.py`, `openrouter.py`, `gateway/openrouter.py`, `layer_contracts.py`, `budget/estimator.py`, `metadata/discovery.py`); github-context data is routed through `env:` instead of inline `${{ }}` interpolation in `council-gate.yml`, `sync-action.yml`, and `release-security.yml` (shell/script injection); the verify cache-affinity hash moves from SHA-1 to SHA-256 (it is an affinity key, never a security use, so the algorithm was always arbitrary); every third-party GitHub Action across all 15 workflows is pinned to an immutable commit SHA and the Railway Dockerfile's `python:3.11-slim` base to a digest; least-privilege `permissions:` blocks were added to workflows that lacked a top-level scope or held overly broad write scopes; and both dependabot ecosystems gained a 7-day cooldown.

### Changed

- `LLM_COUNCIL_TIMEOUT_MULTIPLIER` is documented correctly in the environment reference: it scales every tier timeout (default `1.0`), and is unrelated to the verify path's fixed `VERIFICATION_TIMEOUT_MULTIPLIER` code constant (2.0) it was previously described as.
- **Releases are created and announced automatically after publish ([#645](https://github.com/amiable-dev/llm-council/pull/645), [#646](https://github.com/amiable-dev/llm-council/issues/646))** — `publish.yml` now creates the GitHub Release and posts a Discord announcement. Release creation authenticates with a fine-grained `RELEASE_PAT` so the `release: published` event actually fires `release-security.yml` (releases created with the default `GITHUB_TOKEN` emit no workflow triggers, which is why SBOM and SLSA provenance were never attached); it falls back to `github.token` when the secret is unset or expired, so publish never blocks on PAT rotation — the release is still created, only the SBOM is skipped.
- CVE-2026-77304 is recorded for GHSA-fpxw-qr53-pxfp ([#643](https://github.com/amiable-dev/llm-council/pull/643)).

## [0.45.0] - 2026-08-22

**The Aug-2026 council model refresh.** One change, every tier: the default councils, chairman, and aggregators move to current-generation OpenRouter models per the accepted research in [discussion #636](https://github.com/amiable-dev/llm-council/discussions/636) (tracking: [#635](https://github.com/amiable-dev/llm-council/issues/635)).

### Changed

- **Default model configuration refreshed to the August 2026 market ([#635](https://github.com/amiable-dev/llm-council/issues/635))** — every tier pool, the chairman, and all tier aggregators move to current-generation OpenRouter IDs, verified live against the catalog on 2026-08-22. Highlights: `anthropic/claude-opus-5` replaces `claude-opus-4.8` at the identical $5/$25 price (chairman moves from `google/gemini-3.1-pro-preview` to `claude-opus-5`, activating the ADR-049 prompt-cache path on chairman calls); `openai/gpt-5.6-sol[-pro]` replaces `gpt-5.4`/`gpt-5.4-pro` (the reasoning tier's OpenAI seat drops from $30/$180 to $2/$10 per 1M); two new provider families join — `x-ai/grok-4.6` (frontier) and `z-ai/glm-5.3` (reasoning, replacing the stale `deepseek/deepseek-r1`) — motivated by correlated-judge-error evidence (arXiv 2605.29800; follow-ups [#637](https://github.com/amiable-dev/llm-council/issues/637), [#638](https://github.com/amiable-dev/llm-council/issues/638)). `google/gemini-3.1-pro-preview` is deliberately held: Google ships no Pro-class successor. Full research: [discussion #636](https://github.com/amiable-dev/llm-council/discussions/636). **Migration:** none required — `LLM_COUNCIL_MODELS`, `LLM_COUNCIL_CHAIRMAN`, and YAML pool overrides keep working; prior-generation IDs remain valid on OpenRouter (set them explicitly to keep them). `models/registry.yaml` grows to 61 models / 10 providers (v1.4) with cache-read price classes for the new entries.

## [0.44.0] - 2026-08-22

**Two decided defaults land (ADR-053 #557 / ADR-054 #563).** Both are behavior changes from the 2026-08-21 maintainer decision batch; each has a one-variable escape hatch or a no-op migration. Release tracking: [#632](https://github.com/amiable-dev/llm-council/issues/632).

### Changed

- **`LLM_COUNCIL_FILE_SELECTION` now defaults to `content` ([#557](https://github.com/amiable-dev/llm-council/issues/557), PR [#631](https://github.com/amiable-dev/llm-council/pull/631))** — `verify`/`gate` review **any text file** by default, regardless of extension, closing the gap where a commit touching a `.zig`/`.tf`/`Justfile` could PASS without those files ever being read ([#542](https://github.com/amiable-dev/llm-council/issues/542)). Strictly stricter: nothing reviewed before stops being reviewed, but commits touching previously-unlisted files can gain findings and modest prompt cost; a few extra git calls per verify. The secret denylist and garbage filter are unchanged and still run first. **Migration:** set `LLM_COUNCIL_FILE_SELECTION=allowlist` to restore the previous behavior exactly. Decision evidence: 35 real shadow-mode runs with zero `would_drop` deltas. This release also satisfies the precondition for the coverage-clamp default flip (its own later release, per the sequencing recorded on #557).
- **`confidence` is now explicitly telemetry, and the calibrated PASS gate is removed (ADR-054 D3a, [#563](https://github.com/amiable-dev/llm-council/issues/563), PR [#629](https://github.com/amiable-dev/llm-council/pull/629))** — verify's `confidence`/`confidence_calibrated` are reviewer-agreement-derived heuristics, not calibrated probabilities, and are now documented as such everywhere; no verdict threshold consumes the calibrated value. The `LLM_COUNCIL_CALIBRATED_CONFIDENCE` env flag is **deleted** (it defaulted off and no calibration mapping was ever fittable in practice, so flag-off users — everyone — see byte-identical behavior). **Migration:** none for flag-off users; a flag-on user loses calibrated thresholding. The raw-confidence low-confidence softening on the legacy verdict path is unchanged. D3b (findings-uncertainty confidence) is scoped as [#628](https://github.com/amiable-dev/llm-council/issues/628).

### Fixed

- Corrupt calibration mappings with coordinates outside `[0, 1]` are now rejected on load (soft-fail to identity), matching the existing monotonicity check (found by the [#629](https://github.com/amiable-dev/llm-council/pull/629) council gate).

## [0.43.0] - 2026-08-21

**The #579 extraction chain: grounded consultation + compute-optimal telemetry.** Two features extracted from the STORM/Co-STORM research-mode proposal ([#579](https://github.com/amiable-dev/llm-council/issues/579)) — each justified on its own merits — plus the evidence-hardening their council reviews demanded. Design records: ADR-042 Amendment 1, ADR-044 implementation note.

### Added

- **Caller-supplied evidence on `consult_council` and `POST /v1/council/run` ([#619](https://github.com/amiable-dev/llm-council/issues/619))** — callers with their own retrieval (MCP clients with web search, RAG pipelines) can ground the council's deliberation in supplied context: the same `evidence` items `verify()` accepts (ADR-042 schema, per-tier whole-item budget), rendered into the query for the whole council as fenced, data-not-instructions context. Consult has no gate, so `strength="blocking"` is **downgraded to informational with an explicit warning** (use `verify()` for gate semantics); no evidence ⇒ the query is byte-identical. HTTP responses carry `metadata.evidence` (per-item dispositions, warnings, metrics — never bodies). See the MCP and HTTP API guides.
- **Graduated-depth shadow telemetry (ADR-044 P3 wiring, [#618](https://github.com/amiable-dev/llm-council/issues/618))** — every full council run now appends one content-free JSON line to `.council/depth/decisions.jsonl` answering *"was full depth necessary?"* (full-run CSS + a counterfactual mini-council CSS + a decision classification), computed from data the run already produced: no extra model calls, no response change, soft-fail. This is the evidence that gates the future opt-in depth ladder ([#623](https://github.com/amiable-dev/llm-council/issues/623)); `LLM_COUNCIL_GRADUATED_DEPTH` remains default-off and activates nothing yet. New guide: **Deliberation Depth** (`docs/guides/deliberation-depth.md`). Also hardens the (still-unwired) escalation engine: budget enforcement can no longer be silently bypassed by an unpriceable escalation, and a degenerate empty escalation now stops explicitly.

### Security

- **Evidence bodies can no longer forge the `<evidence_item>` structural boundary ([#625](https://github.com/amiable-dev/llm-council/issues/625); found by the council gate on [#624](https://github.com/amiable-dev/llm-council/pull/624))** — on both the consult and verify paths, the exact tag sequences inside an evidence body are entity-encoded before budgeting (so the fail-closed oversized-blocking check sees final bytes), each occurrence recorded as a structured `evidence_tag_neutralized` warning. Clean bodies render byte-identically (prompt-cache goldens unaffected). Only the exact tag name is touched — `<evidence_item_count>`-style content passes through.

### Fixed

- Snapshot-resolution failures now name the repository root that was searched ([#617](https://github.com/amiable-dev/llm-council/issues/617)) — "not found" in a multi-repo session is frequently "found nothing *here*", which the operator previously could not tell.

### Testing

- The verify event-loop regression test can now actually fail ([#620](https://github.com/amiable-dev/llm-council/issues/620)).

## [0.42.0] - 2026-08-20

**Correctness pass over configuration, health reporting, and bias measurement.** Seven changes from an issue-review sweep, several of which found that a subsystem was silently reporting something other than reality. Two carry behaviour changes worth reading before upgrading: the bias `position` semantics and what `council_health_check` reports.

### Fixed

- **`verify()`/config: YAML was silently discarded ([#591](https://github.com/amiable-dev/llm-council/issues/591))** — `load_config()` only ever honoured one of the two shapes this repo ships. Any config with sections at the top level (the shape `llm_council.yaml.example` uses — **the template users are told to copy**) was almost entirely ignored: sibling sections were never read, and `council:`'s own contents were dropped by pydantic's `extra="ignore"` because `models`/`chairman` aren't `UnifiedConfig` fields. No error, no warning; hardcoded defaults applied. Both shapes are now supported, detected exactly rather than heuristically. The shipped `.example` template was **entirely inert** before this and now works.
- **Unknown config keys are no longer silent ([#591](https://github.com/amiable-dev/llm-council/issues/591))** — unrecognised keys, at the top level and inside a `council:` block, are logged and raise under `load_config(..., strict=True)`. `extra="ignore"` is deliberately unchanged (`forbid` would hard-break configs carrying an unrecognised section today). This immediately surfaced three long-dead keys in this repo's own `llm_council.yaml`.
- **Chairman errors surfaced as `(error: )` ([#594](https://github.com/amiable-dev/llm-council/issues/594))** — `str(e)` is `""` for any exception constructed without a message, and `.get(key, default)` doesn't fire its default for a present-but-empty value, so a real chairman outage produced an error message with **empty parentheses** and no way to tell a rate-limit from a 5xx from a parse failure. Fixed at both ends: the detail now names the exception type, and the consumer uses `or`. Applied to the three gateway routers that share the response shape. Restores what [#397](https://github.com/amiable-dev/llm-council/issues/397) and [#403](https://github.com/amiable-dev/llm-council/issues/403) were for.
- **Bias `position` recorded the wrong quantity ([#611](https://github.com/amiable-dev/llm-council/issues/611))** — `BiasMetricRecord.position` is documented as *"Display position during peer review"* but was populated from `enumerate()` over the reviewer's **output ranking**. This **inverted** the ADR-047 P4 amplification signal: on a session where reviewers agreed while favouring the model displayed *last*, `position_alignment` read **+0.993 / `amplification_suspect: True`** before the fix and **−0.993 / `False`** after. `llm-council bias-report --amplification` was flagging clean sessions.
- **Config was frozen at import ([#609](https://github.com/amiable-dev/llm-council/issues/609))** — `COUNCIL_MODELS`, `CHAIRMAN_MODEL`, `OPENROUTER_API_KEY`, `TIER_MODEL_POOLS` and `CONFIDENCE_CONFIGS` were computed once when `mcp_server` was imported, so a key or pool configured afterwards (keychain re-auth, `llm-council setup-key`, an env change in a long-lived process) never reached them. Now resolved on access via PEP 562; the public names are unchanged and `unittest.mock.patch` still works on them.

### Added

- **`council_health_check(deep=True)` probes the chairman ([#596](https://github.com/amiable-dev/llm-council/issues/596))** — the default probe pings a cheap lite model, so it answers *"is the API reachable"*, not *"will the council complete"*. During a ~1h chairman outage it reported `ready: true` throughout while every real run failed. The default probe now declares `probe_scope: "connectivity_only"` with a caveat; `deep=true` probes the configured chairman and reports `ready: false` when synthesis would fail. Opt-in, because it costs a real chairman call.
- **`council_health_check(tier=...)`** — reports readiness for the tier a real run would use, mirroring `consult_council`'s resolution including its fallback to `high`.
- **Rubric criteria order can be randomized ([#592](https://github.com/amiable-dev/llm-council/issues/592))** — `RUBRIC_RANDOMIZE_DIMENSION_ORDER` / `evaluation.rubric.randomize_dimension_order`, **default off**. The five rubric criteria were otherwise listed in one fixed order for every reviewer of every run, so a judge's position preference applied systematically rather than averaging out. Flag-off renders a byte-identical prompt (golden-tested).

### Changed

> [!IMPORTANT]
> **`council_health_check` now reports what a real run would do.** `models`/`council_size` come from the **tier-resolved** pool rather than the flat `council.models` list, since `consult_council` always runs the former; when the two disagree the response gains `configured_council_models` and a `config_warnings` entry. `ready` is now `false` when the tier cannot be resolved or resolves to no models — connectivity alone is no longer sufficient. **If you gate CI on `ready`, it can now be `false` in cases that previously reported `true`** — in each case because a real run would have failed.

> [!IMPORTANT]
> **Bias record schema `1.1.0` → `1.2.0` ([#611](https://github.com/amiable-dev/llm-council/issues/611)).** The meaning of an existing field changed, so records written before this release carry a ranking index under `position` while new ones carry a display index. Position analyses (`aggregate_position_bias`, `session_agreement_decomposition`) now **skip pre-1.2.0 records** rather than averaging two different quantities — so historical position/amplification output will shrink or empty until new data accumulates. Older records remain fully valid, and are still used, for score, reviewer-calibration and length analyses. `BiasMetricRecord.position_is_display_order` exposes the distinction; the CSV export carries `schema_version`.

- **`llm_council.yaml.example`** — the `metrics:` block was invalid (no such section) and is corrected to `observability.metrics`, so the shipped template loads without warnings.

### Documentation

- **ADR-017 Amendment 1: per-reviewer response-order randomization is declined** ([#602](https://github.com/amiable-dev/llm-council/issues/602), closed as superseded). Answers the ADR's own open Council Review Question 1 with a decision and its reasoning: at N=4–5 reviewers it decorrelates position bias into noise rather than cancelling it, the project's own bias metrics cannot resolve the difference, and it would dissolve the very metric it aims to support. Three checkable conditions that would reopen it are recorded, along with the full implementation contract, so the decision is revisitable rather than lost.
- `docs/guides/mcp.md` documents both new `council_health_check` parameters and warns explicitly that `ready: true` does not mean synthesis will succeed.

## [0.41.1] - 2026-08-20

Patch release: ships the dependency-security floor that just missed the v0.41.0 tag, and refreshes the stale MCP registry card.

### Security

- **`mcp` optional-dependency floor raised to `>=1.28.1,<2`** (was `>=1.22.0,<1.27`) — 1.28.1 carries the upstream fixes for three GHSA advisories in the MCP Python SDK: HTTP transports serving session requests without verifying the authenticated principal, experimental task handlers allowing cross-client task access/cancellation, and missing WebSocket Host/Origin validation. The llm-council MCP server itself runs over stdio, where these transports are not in play, but installs of the `[mcp]` extra previously resolved a vulnerable-range SDK. The v2 SDK migration (Tasks wiring) remains tracked in [#425](https://github.com/amiable-dev/llm-council/issues/425).

### Fixed

- `server-card.json` (the static SEP-2127 registry card at the repo root) had rotted at v0.37.1 — regenerated; tool registry content was unchanged, only the version stamp.

## [0.41.0] - 2026-08-20

Minor release: makes ADR-053 shadow-mode telemetry durable — the reviewable evidence that gates the announced file-selection and coverage-clamp default flips ([#557](https://github.com/amiable-dev/llm-council/issues/557)).

> [!NOTE]
> This is the first of the two minor releases' advance notice promised in v0.40.0 before the coverage-clamp default flips from `warn` to `clamp`. The notice in the v0.40.0 entry below still applies: to prepare, set `LLM_COUNCIL_COVERAGE_POLICY=clamp` early and/or run `LLM_COUNCIL_FILE_SELECTION=shadow` — which, as of this release, leaves a reviewable record.

### Added

- **Shadow-mode selection decision log ([#595](https://github.com/amiable-dev/llm-council/issues/595))** — with `LLM_COUNCIL_FILE_SELECTION=shadow`, every `verify`/`gate` run now appends one JSON line — `{ts, snapshot_id, candidates, selected, would_add, would_drop}` — to `.council/selection/decisions.jsonl` (the ADR-047 screening-log pattern). Previously the content-vs-allowlist delta was only a `logger.info` line, which no entry surface's default logging configuration displays, so shadow runs left no reviewable evidence for the [#557](https://github.com/amiable-dev/llm-council/issues/557) flip decision. Every shadow run is recorded, empty deltas included, so the delta *rate* is measurable; paths only, never file contents; soft-fail — recording can never affect selection. `allowlist` (default) and `content` modes write nothing.

### Fixed

- `uv.lock` was missing the lock entry for the `pathspec` runtime dependency declared in v0.40.0 ([#554](https://github.com/amiable-dev/llm-council/issues/554)); lockfile refreshed, no code change.

## [0.40.1] - 2026-07-13

Patch release: fixes an unbounded `verify()` hang plus several robustness bugs surfaced while diagnosing it, and hardens two flaky/weak tests in the same area. No behavior changes for callers beyond the fixes themselves.

### Fixed

- **`verify()` could hang indefinitely with no timeout ([#582](https://github.com/amiable-dev/llm-council/issues/582))** — `_fetch_file_at_commit_async`'s per-file `git show` spawns with both stdout and stderr piped but only drained stdout. If the child wrote enough to stderr (LFS/submodule/CRLF chatter) to fill the OS pipe buffer before anyone read it, it could close stdout cleanly while never exiting — and the following `proc.wait()` had no timeout at all. This step runs entirely before `run_verification()`'s ADR-040 global deadline is even reached, so nothing else bounded it either. Both `proc.wait()` call sites are now wrapped in `asyncio.wait_for`, with a bounded reap-after-kill fallback.
- **`target_paths=[]` was silently treated the same as `None` ([#584](https://github.com/amiable-dev/llm-council/issues/584))** — an explicit empty list ("review zero files") is falsy in Python, so it fell through to the `git diff-tree` "no target_paths given" branch and fetched every changed file instead of none.
- **Per-batch file-content budget could overshoot by up to one whole per-file budget** ([#584](https://github.com/amiable-dev/llm-council/issues/584)) — the limit check ran before adding a file's content, not after. Corrected while preserving the documented guarantee that the first file is always included in full, even when its own truncation marker pushes it slightly over budget.
- **Content-mode git calls could exceed the OS `ARG_MAX` on large commits** ([#584](https://github.com/amiable-dev/llm-council/issues/584)) — `_blob_sizes`/`_text_paths`/`_reviewability_attrs` (used only under `LLM_COUNCIL_FILE_SELECTION=content`/`shadow`) spread an unbounded candidate-path list directly into subprocess argv; a sufficiently large vendoring/import commit could exceed it, silently dropping every path in the failed call as omitted/binary. Now chunked (`GIT_ARGV_BATCH_SIZE=200`) and merged.
- **`git diff-tree` discovery failures were silently swallowed** ([#584](https://github.com/amiable-dev/llm-council/issues/584)) — a bare `except Exception: pass` meant a real failure (missing git binary, corrupt repo) resulted in reviewing zero files with no signal at all. Now logged and surfaced as an `expansion_warnings` entry.
- **Path validation over-rejected legitimate filenames** containing the substring `..` (e.g. `version..txt`) — now checks path components, which still catches every real traversal case.
- Minor: git's actual error message is now included when a file fetch fails (previously discarded); an unrecognized git object type (e.g. a submodule gitlink) is now recorded with the more precise `unknown_object` reason instead of `not_found`; `llm-council ignore --print-defaults` now lists the `.config/gcloud/**`-style compound secret-directory rules it was omitting.

### Testing

- Replaced a flaky wall-clock-based concurrency test and a no-op semaphore-bound assertion in the verify test suite with deterministic equivalents ([#585](https://github.com/amiable-dev/llm-council/issues/585)).

## [0.40.0] - 2026-07-11

**Content-aware verify file selection + coverage accounting (ADR-053, epic [#546](https://github.com/amiable-dev/llm-council/issues/546) P3).** Completes the file-selection redesign begun in v0.39.0's security fix. Everything here is **opt-in and byte-identical by default** — no verify verdict changes on upgrade. Closes [#542](https://github.com/amiable-dev/llm-council/issues/542) (unlisted languages silently dropped).

> [!IMPORTANT]
> **Upcoming default change — the coverage clamp will become the default.** Today the clamp is opt-in (`LLM_COUNCIL_COVERAGE_POLICY=warn` by default — receipt only, no verdict effect). **In a future minor release the default flips to `clamp`**, so a `verify`/`gate` `pass` over a changed-or-explicitly-named file the council did **not** review (in the default `allowlist` file selection, that means any unlisted-extension text file — a `.zig`, `.tf`, `.dart`, …) will return `unclear(incomplete_coverage)` instead, and `llm-council gate` will refuse an explicit `LLM_COUNCIL_COVERAGE_POLICY=warn`. **To prepare now:** set `LLM_COUNCIL_COVERAGE_POLICY=clamp` to adopt it early, and/or run `LLM_COUNCIL_FILE_SELECTION=shadow` to see which files content-mode selection would review that the allowlist drops. The flip will ship as its own `### Changed` release with no fewer than two minor releases' notice from this one.

### Added

- **Content-aware file classification (ADR-053 Q1, [#552](https://github.com/amiable-dev/llm-council/issues/552))** — `LLM_COUNCIL_FILE_SELECTION=content` replaces the ~140-entry `TEXT_EXTENSIONS` allowlist with git's own rule (a blob is text iff its first 8000 bytes contain no NUL), read via `git --attr-source=<sha> grep -I`, which also honours the snapshot's `.gitattributes` `binary`/`-diff`. Reviews any text file — `.zig`, `.tf`, `.dart`, `.sol`, `.gleam`, `LICENSE`, `CODEOWNERS`, shebang scripts — with no per-language list edit. `shadow` mode logs what content selection would change while acting on the allowlist; `allowlist` (default) is byte-identical.
- **Reviewability filtering (ADR-053 Q2, [#553](https://github.com/amiable-dev/llm-council/issues/553))** — in content mode, `linguist-generated`/`linguist-vendored` paths (from the snapshot's `.gitattributes`) are omitted, and `.svg` is treated as noise unless `LLM_COUNCIL_REVIEW_SVG=true`.
- **`.llmignore` family support (ADR-053 Q3b, [#554](https://github.com/amiable-dev/llm-council/issues/554))** — content mode honours the first present of `.llmignore` → `.aiexclude` → `.aiignore` → `.cursorignore` → `.codeiumignore` (read from the snapshot, gitignore syntax via `pathspec`). Additive narrowing only — the compiled-in secret boundary always wins. New `llm-council ignore` command (`--print-defaults` / `--explain PATH` / `--init`) — ergonomics only; it never writes a file without `--init`.
- **Coverage receipt (ADR-053, [#555](https://github.com/amiable-dev/llm-council/issues/555))** — every `verify` response carries a typed `coverage` object: which requested paths were `reviewed` vs `omitted` (each with a `{path, reason, origin}` — `denied_secret` records the path only, never the value), an `explicit_omitted` flag, and a `conservation_ok` invariant marker. Machine-readable replacement for parsing `expansion_warnings` prose.
- **Coverage clamp, opt-in (ADR-053, [#556](https://github.com/amiable-dev/llm-council/issues/556))** — `LLM_COUNCIL_COVERAGE_POLICY` in `clamp` / `fail` / `warn` (**default `warn` — see the upcoming-change note above**). Under `clamp`, a `pass` over an unreviewed changed-or-explicit file becomes `unclear(incomplete_coverage)`; `LLM_COUNCIL_COVERAGE_ACK_REASONS` (default `binary,generated,vendored,too_large,ignored,noise`) acknowledges expected omissions so the clamp fires only on the surprising ones (`non-text`, `not_found`, `truncated`, `denied_secret`). Adds `incomplete_coverage` to the `unclear_reason` taxonomy.

### Fixed

- **Unlisted languages are no longer silently dropped ([#542](https://github.com/amiable-dev/llm-council/issues/542))** — via content-mode selection (they are reviewed) and the coverage receipt/clamp (their omission is visible/actionable). The #533/#539 "add one extension per release" treadmill is over.
- **`pathspec>=0.12.0`** added as a runtime dependency (pure-Python; used for `.llmignore` matching).

## [0.39.0] - 2026-07-10

**Verify file-selection trust boundary + verdict-integrity fixes (ADR-053, epic [#546](https://github.com/amiable-dev/llm-council/issues/546))** — closes a credential-transmission defect in `verify()` and repairs three verdict-integrity bugs found while fixing it. Minor release (not patch) because it changes user-facing behaviour on several paths and carries a security advisory; see the "Changed" notes before upgrading a gate you depend on.

### Security

- **`verify()` could transmit committed credential files to third-party LLM providers** ([#543](https://github.com/amiable-dev/llm-council/issues/543), [#540](https://github.com/amiable-dev/llm-council/issues/540); advisory forthcoming). With `target_paths` omitted — the **default** at `run_verification()` and the MCP `verify` tool — no file filter ran at all: any commit that merely *touched* a `.env` sent its contents to the configured provider, along with binary blobs and lockfiles, with an **empty** `expansion_warnings`. Independently, `.env`, `.npmrc`, and `.yarnrc` were on the `TEXT_EXTENSIONS` allowlist (`.npmrc`/`.yarnrc` routinely hold `_authToken`). **Only committed content was ever reachable** — files are read via `git show <sha>:<path>`, never the filesystem, so untracked/`.gitignore`d files were never affected. Affected `>= 0.22.0` (the first release whose verification path embedded file contents; verified by reading the code at each tag, not `git log -S`). Fixed by routing every candidate path through a single non-bypassable selector and adding a compiled-in, case-insensitive, non-overridable secret-path denylist that excludes credential files before any blob is read.
  - **If you committed credentials to your repository and ran `council-verify`, `council-gate`, or the MCP `verify` tool over a commit that touched them, those credentials were transmitted to your LLM provider and may be retained under its terms. Rotate them.** Anyone affected had already committed secrets to git, so those secrets were arguably compromised before Council read them; rotation is warranted regardless.
- **`snapshot_id` is now validated at the `run_verification()` boundary** ([#549](https://github.com/amiable-dev/llm-council/issues/549)), not only in the Pydantic model. Defense in depth — the context manager already re-validated before any git argv call, so this was not a live hole — closing the argument-injection class ahead of the pathspec-style git calls a later release will add.

### Changed

- **`verify()` no longer softens a mechanical verdict with a review-quality heuristic** ([#560](https://github.com/amiable-dev/llm-council/issues/560), behind `LLM_COUNCIL_STRUCTURED_FINDINGS`). Under the structured-findings gate the verdict is now purely `policy(findings)`; a `pass` is downgraded to `unclear` only when the deliberation itself was degraded (`pass_blocked_by=deliberation_invalid`), not when reviewers scored the artifact merely good. Across 539 local transcripts the old behaviour turned 21 of 22 chairman-approved runs into `unclear` (4.5% pass vs 81% on the legacy path). **A gate you tuned against the old, over-conservative behaviour will now return `pass` where it previously returned `unclear`.** The review-agreement figure is still reported, renamed `diagnostics.deliberation_agreement`.
- **The `target_paths=None` path now filters.** Binaries, lockfiles, and (per the Security note) credential files stop appearing in prompts, so some verdicts will move. That is the fix, not a regression.
- **Verify timeouts are now enforced as wall-clock deadlines** ([#545](https://github.com/amiable-dev/llm-council/issues/545)). ADR-040's per-stage waterfall budget was only ever applied as an `httpx` per-operation timeout, which does not bound total elapsed time, so a slow stage could starve the chairman to a 1-second budget and return `unclear(infra_failure)` with no verdict. Runs that previously timed out with no result now complete; a small stage-3 budget is reserved so synthesis is never starved.

### Fixed

- **Binary-verdict parse failures are now visible** ([#544](https://github.com/amiable-dev/llm-council/issues/544)) — `diagnostics.verdict_parse` (`ok`/`error`/`absent`) and `verdict_parse_error` distinguish a malformed chairman verdict from a disabled findings flag, instead of silently falling back to prose parsing.
- **The binary-verdict JSON extractor no longer grabs `findings[0]`** ([#561](https://github.com/amiable-dev/llm-council/issues/561)). Its legacy regex matched the first brace-free object, which — since ADR-051 made the payload findings-first — is a finding, not the verdict, so well-formed chairman output that omitted a closing code fence raised "Missing required field: verdict". The verdict and findings parsers now share one LLM-resilient extractor (`llm_council.json_extract`).
- **`GARBAGE_FILENAMES` directory entries now match.** `node_modules`, `__pycache__`, and `.git` were compared against the basename only, so committed `node_modules` was reviewed; every path component is checked now.

### Notes

- ADR-053's design work beyond the security fix (content-sniffing file classification, the coverage receipt, the coverage clamp, `.llmignore` support) is **deferred** to later releases and tracked under epic [#546](https://github.com/amiable-dev/llm-council/issues/546). The verdict-confidence calibration question this epic surfaced is tracked in [#563](https://github.com/amiable-dev/llm-council/issues/563).

## [0.38.2] - 2026-07-09

### Fixed

- **`verify()`/`council-gate` silently excluded `uv.lock` from review ([#533](https://github.com/amiable-dev/llm-council/issues/533))** — `.lock` was missing from `TEXT_EXTENSIONS`, so `_is_text_file("uv.lock")` returned `False` and a `target_paths=["uv.lock"]` call resolved to zero files, raising `SnapshotResolutionError` instead of reviewing the file. Discovered during the [epic #526](https://github.com/amiable-dev/llm-council/issues/526) Dependabot sweep, where every `uv.lock`-only PR had to fall back to the D10 manual-coverage path. Deny-listed lockfiles (`yarn.lock`, `poetry.lock`, etc.) remain excluded via the separate `GARBAGE_FILENAMES` check, unaffected by this change.

### Security

- **Filed [#540](https://github.com/amiable-dev/llm-council/issues/540)** — a Council review surfaced (pre-existing, unrelated to the fix above) that `.env`/`.env.example`/`.env.sample` in `TEXT_EXTENSIONS` means a `target_paths` directory scan can read real secrets into a verification prompt sent to third-party LLM providers. Not yet fixed — tracked as a design decision.

## [0.38.1] - 2026-07-09

### Security

- **Dependabot remediation sweep ([epic #526](https://github.com/amiable-dev/llm-council/issues/526))** — closed all 72 open Dependabot alerts (2 critical, 21 high, 28 medium, 21 low) across 19 packages, all resolved via `uv.lock` package bumps (no application code changes):
  - `litellm` 1.80.11 → 1.91.1 ([#527](https://github.com/amiable-dev/llm-council/issues/527)) — 2 critical + 6 high, including an auth-bypass-via-Host-header-injection CVE. Optional `[ollama]`-extra dependency only.
  - `starlette` 0.50.0 → 1.3.1, `python-multipart`, `cryptography`, `urllib3`, `pyjwt`, `vcrpy`, `mcp` ([#528](https://github.com/amiable-dev/llm-council/issues/528)) — 27 high-severity-bearing alerts across the HTTP/MCP request stack. Also bumps `fastapi` 0.123.0 → 0.139.0 (not itself flagged; required transitively to unblock the starlette fix version).
  - `aiohttp` 3.13.2 → 3.14.1 ([#529](https://github.com/amiable-dev/llm-council/issues/529)) — 29 alerts, the single largest package in the sweep.
  - `pydantic-settings`, `pymdown-extensions`, `idna`, `python-dotenv`, `pytest`, `requests`, `filelock`, `pygments` ([#530](https://github.com/amiable-dev/llm-council/issues/530)) — 8 remaining medium/low alerts.
  - Verified via [#531](https://github.com/amiable-dev/llm-council/issues/531): zero open Dependabot alerts remain, no new alerts introduced by the resolution changes, full test suite green throughout.
  - Also fixed in passing: `verify()`/`council-gate` silently excluded `uv.lock` from review (`.lock` missing from `TEXT_EXTENSIONS`) — tracked separately as [#533](https://github.com/amiable-dev/llm-council/issues/533).

## [0.38.0] - 2026-07-09

**Gateway routing + optional chairman bypass ([#519](https://github.com/amiable-dev/llm-council/pull/519), external contribution from [@pczerkas](https://github.com/pczerkas)).**

### Added

- **Gateway-aware endpoint resolution for council queries** — council model queries now honor `gateways.default` and `gateways.providers.<name>.base_url`/`.api_key` instead of always hitting OpenRouter, via a new `llm_council.gateway.resolver` module. Adds a per-gateway `gateways.model_name_map` config field so a single tier pool can serve gateways with different model-id conventions (e.g. Requesty rejects OpenRouter's `:free` suffix). OpenRouter remains the default/fallback; existing configs are unaffected. Note: this resolves routing on the code path that's actually live today (`gateway_adapter.py`'s direct-call fallback) rather than the ADR-023 `GatewayRouter`/`RequestyGateway` class abstraction, which is currently unreachable via config — see [#524](https://github.com/amiable-dev/llm-council/issues/524).
- **`chairman_disabled` council option** — `chairman_disabled: true` (or `LLM_COUNCIL_CHAIRMAN_DISABLED=true`) skips Stage 3 chairman synthesis and returns the top-ranked Stage 1 response directly, for workflows where a chairman-synthesized answer isn't required. **Never enable this for BINARY-verdict use** (`council-verify`/`council-gate`, CI approval gates) — no verdict is computed; the verify API reports `verdict: "unclear"`, `unclear_reason: "chairman_disabled"` instead of a fabricated pass/fail. See [Verification guide](docs/guides/verify.md#reading-an-unclear-verdict-adr-047).

### Fixed

- **`chairman_disabled` no longer corrupts BINARY verdicts** — pre-merge review caught that `build_verification_result()` was falling through to the legacy regex verdict-extractor on a `chairman_disabled` response, scraping a raw Stage-1 peer answer (never intended as a verdict) for approval/rejection language. Now short-circuits to an explicit `verdict: "unclear"` / `diagnostics.verdict_source: "chairman_disabled"` instead of a possible fabricated pass/fail.
- **README documented a nonexistent `LLM_COUNCIL_USE_GATEWAY` env var** under "Enable the gateway layer" — the variable is never read anywhere in `src/`, so following that instruction silently did nothing. Replaced with a pointer to the config that actually routes live traffic (`gateways.default` / `gateways.providers.*`).

## [0.37.1] - 2026-07-05

### Fixed

- **Release housekeeping** — the `v0.37.0` git tag was cut one commit early and did not include the `chore(release): Prepare v0.37.0 release` commit (the CHANGELOG `[0.37.0]` heading + the ADR-051 Status → Implemented flip). The published `0.37.0` wheel was functionally complete (all ADR-051 C4–C6 code was already on `master`); this patch re-tags so the release commit is included in the tagged history. **No functional or API change from `0.37.0`.**

## [0.37.0] - 2026-07-05

**Verify Findings Channel — telemetry, diagnostics & docs (ADR-051, C4–C6 of epic [#484](https://github.com/amiable-dev/llm-council/issues/484))** — completes the epic on top of the v0.36.0 mechanical gate. Still behind `LLM_COUNCIL_STRUCTURED_FINDINGS` (**default OFF; flag-off byte-identical**); the whole epic remains non-breaking and the default-ON flip is a separate later release.

### Added

- **Docs sweep + response-field drift guard (ADR-051 C6, #490)** — the full `verify` response contract (`VerifyResponse` + nested `Finding`/`VerifyDiagnostics`) is documented field-by-field in `docs/guides/verify.md`, with a consumer migration note (**stop keying on `blocking_issues == []`; key on `verdict` + `findings`/`severity`**) propagated to the MCP guide, the CI/CD blog, and the bundled `council-verify`/`council-gate` skills. New `TestVerifyResponseFieldDrift` guard in `tests/test_docs_drift.py` fails CI on any undocumented response field.
- **Consistency-invariant + severity telemetry (ADR-051 C4, #488)** — `diagnostics.findings_by_severity` (per-severity counts, surfacing severity mis-labelling) and a defensive `diagnostics.verdict_evidence_mismatch` marker that asserts the mechanical-gate invariant (a `fail` iff a `critical` finding exists) and logs if it is ever violated.
- **Inner-verdict diagnostics (ADR-051 C5, #489)** — `diagnostics.inner_verdict`/`inner_confidence`/`inner_confidence_calibrated` capture the structured verdict **before** the low-confidence UNCLEAR softening (nested under `diagnostics` so consumers can't parse them to bypass the gate). The mechanical block recomputes agreement-confidence for its verdict and applies all result mutations atomically (calibrated once, throw-free apply) so a mid-computation error leaves the legacy result intact.

## [0.36.0] - 2026-07-05

**Verify Findings Channel — structural fix, opt-in (ADR-051, C1–C3 of epic [#484](https://github.com/amiable-dev/llm-council/issues/484))** — fixes the field-reported defect where `verify()`'s `blocking_issues` was `[]` on nearly every call (the verdict came from a structured path while `blocking_issues` was regex-scraped from chairman prose modern models don't format with `SEVERITY:` markers). Behind the new `LLM_COUNCIL_STRUCTURED_FINDINGS` flag (**default OFF — additive, non-breaking; flag-off is byte-identical**) the chairman now emits a structured `findings[]` array and the verdict is **computed from it by host code** (the "mechanical gate": any `critical` finding ⇒ `fail`), so the verdict can't decouple from the evidence and `blocking_issues` = the critical subset. This is the core of ADR-051; the consistency-invariant telemetry (C4), inner-verdict diagnostics (C5), docs sweep (C6), and the eventual default-ON flip (a separate breaking release) follow. Two Council reviews + an enforcement-fork review shaped the mechanical-gate design; the findings parser itself was hardened across ~10 Council rounds (string-aware JSON extraction, fail-safe severity normalization, no-drop findings).

### Added

- **Mechanical verdict + derived `blocking_issues` (ADR-051 C3, #487)** — `findings.verdict_policy()` computes the verdict as a pure function of the findings (any `critical` ⇒ `fail`); `blocking_issues` is the critical subset. Severity is normalized **fail-safe** (a missing/unrecognized/typo'd severity ⇒ `critical`, never a silent false-pass); the confidence→`unclear` softening is unchanged. Flag-off and the parse-fallback path keep the legacy prose behavior (the #355 non-fabrication guard is preserved).
- **Structured findings emission (ADR-051 C2, #486)** — the chairman's BINARY-verdict JSON gains a findings-first `findings[]` array; `findings.parse_findings()` extracts it with an LLM-resilient, string-aware balanced-brace JSON scanner and soft-fails to the legacy path (`findings_source`/`fallback_reason` recorded).
- **Findings/diagnostics schema + flag (ADR-051 C1, #485)** — `Finding` and `VerifyDiagnostics` models, additive `VerifyResponse.findings`/`.diagnostics` (empty defaults), and the `LLM_COUNCIL_STRUCTURED_FINDINGS` opt-in flag (default off). `blocking_issues` type unchanged (`List[BlockingIssueResponse]`).

## [0.35.0] - 2026-07-04

**PostHog LLM Analytics Emission (ADR-050)** — epic [#472](https://github.com/amiable-dev/llm-council/issues/472). Verify telemetry stops being local-only: an **opt-in, off-by-default** emitter sends one `$ai_generation` event per council-member model to PostHog, so cost trends, the ADR-049 cache-hit-rate guard, and Council calibration land in a dashboard instead of a grep. Every external claim was verified against primary PostHog docs (adversarial deep-research, 92 agents) plus empirical checks of the live receiving project, then Council-reviewed; the feature-flag tier-routing slice (ADR-050 Part 4) was deferred to its own ADR as a critical-path concern.

### Added

- **Adjudication `$ai_metric` contract (ADR-050 D4, #476)** — `observability/adjudication.py` `emit_adjudication(verification_id, disposition, …)` posts a human disposition (`real`/`marginal`/`refuted`/`pass-clean`) onto a verify trace by emitting a follow-up `$ai_metric` keyed to the same `$ai_trace_id = verification_id`, with a numeric `metric_value` (for TPR/FPR trends) plus a text `adjudication_label`. The cross-repo hook for epic-loop's retro — not PostHog's automated Evaluations product (refuted as a retroactive-score sink). Required-input validation is strict; emission is soft-fail + opt-in.
- **Content-free privacy + residual-leakage rules (ADR-050 D3, #475)** — the property mapper is an allowlist, not a passthrough: `$ai_input`/`$ai_output_choices` are never emitted (council prompts carry customer code); `scrub_exception` logs the exception type only so a provider error echoing the prompt can't leak; `subject_sha` stays an opaque digest.
- **`$ai_generation` emission per member call (ADR-050 D2, #474)** — maps the ADR-011 `usage.by_model` summary to one `$ai_generation` per member, keyed to `$ai_trace_id = verification_id`. `$ai_input_tokens` is clamped to the non-cached count (`max(0, prompt − cache_read)`) so PostHog's hit-rate tile isn't double-counted; `$ai_total_cost_usd` carries our ADR-011 ground truth (overriding PostHog's auto-calc) only when `cost_known`. Wired into the verify result path, gated before import so it's byte-identical when disabled.
- **PostHog emitter foundation (ADR-050 D1, #473)** — opt-in, off-by-default emitter (`observability/posthog_emitter.py`): `POSTHOG_API_KEY` + `POSTHOG_HOST` (default EU ingestion host `eu.i.posthog.com`), an import-guarded lazy client (the optional `posthog` SDK is never imported when unconfigured), a non-blocking batched soft-fail `emit()`, and a bounded idempotent `shutdown()` (daemon-thread flush joined with a timeout so a stuck flush can't hang the process). New `[posthog]` extra.

## [0.34.0] - 2026-07-04

**Prompt Caching Across Gateways (ADR-049)** — epic [#458](https://github.com/amiable-dev/llm-council/issues/458). Verification rounds re-send a nearly identical prompt every round; this release makes the stable prefix actually cacheable and the cache observable. Stable-prefix-first prompt assembly (D1), Anthropic `cache_control` breakpoints + OpenRouter session affinity on the verify path (D2, default ON — price-class-only, empirically verified −92% read cost on the production route), cache price classes in registry estimates (D3), cache-write/route/session telemetry with log-only hit-rate reconstruction (D4), and a per-path TTL knob with an opt-in live probe (D5). Every decision traces to the ADR's research matrix — vendor docs adversarially verified plus two-call probes on our own key; refuted routes (OpenAI/Gemini/DeepSeek via OpenRouter) are documented with a quarterly re-probe note.

### Added

- **Prompt-cache TTL knob + live probe (ADR-049 D5, #463)** — `LLM_COUNCIL_PROMPT_CACHE_TTL` (`5m` | `1h`) overrides the per-path TTL rendered into the Anthropic `cache_control` directive; the verify path defaults to `1h` (verification rounds arrive 3–11 minutes apart — a lapsed 5-minute cache pays the write premium every round), interactive paths to `5m`; invalid values fall back to the path default. Named distinctly from the pre-existing `LLM_COUNCIL_CACHE_TTL` (response cache, seconds). Adds the opt-in live two-call cache probe test (`LLM_COUNCIL_LIVE_CACHE_PROBE=true`, ~$0.05 real spend, never in CI) asserting second-call cache reads > 0 and a discounted `usage.cost`, with the quarterly re-probe note for the refuted OpenAI/Gemini/DeepSeek-via-OpenRouter matrix rows.
- **Cache-write + route/session telemetry (ADR-049 D4, #462)** — cache-WRITE tokens are now captured per call (Anthropic direct `cache_creation_input_tokens` / per-TTL sub-object; OpenRouter `prompt_tokens_details.cache_write_tokens`) and aggregated through the ADR-011 usage block (per stage / model / total) into verify `input_metrics.cache_write_tokens`; each call records its serving `route` and `session_id`, and `input_metrics.cache_session_id` groups verification rounds so the prompt-cache hit rate per subject is reconstructable from `.council/logs` alone. A missing provider field degrades to 0 (full-price accounting) — never a crash or a fabricated figure.
- **Cache price classes in cost estimation (ADR-049 D3, #461)** — `registry.yaml` pricing entries gain optional `cache_read` / `cache_write_5m` / `cache_write_1h` per-1K price classes (populated for Anthropic models at the verified 0.1× / 1.25× / 2× prompt-price multipliers), and `CostResolver.resolve` prices the provider's separate cache token fields on the registry-estimate path. An entry without a cache class bills those tokens at the prompt price (documented default), and the provider-cost path (OpenRouter/Requesty `usage.cost`) is untouched — ground truth already includes the cache discount and wins unconditionally.
- **Prompt-cache injection + session affinity (ADR-049 D2, #460)** — the verify path now publishes its D1 segment map into a request-scoped `CacheContext` (ContextVar, zero signature changes); `build_openrouter_payload` consumes it to place Anthropic `cache_control` breakpoints (ephemeral, 1h TTL, at the evidence and subject boundaries — empirically verified −92% read / 1.25× write pass-through on the OpenRouter route) and an OpenRouter `session_id` affinity key (`verify:{subject-digest}`, stable across rounds, never per-SHA). Safety rails: per-model minimum-prefix guards (Fable 5: 512 / Opus 4.8 & Sonnet 5: 1,024 / Haiku 4.5 and unknown: 4,096 tokens), injection only when the outgoing prompt matches the published segment map (stage-2/3 prompts are a no-op), ≤2 of Anthropic's 4 breakpoints used, byte-identical reassembly test-pinned. `LLM_COUNCIL_PROMPT_CACHING=false` kill-switch restores byte-identical payloads (default ON — price-class-only change). The OpenRouter gateway declares a `CachingCapability` descriptor (`explicit` / `anthropic_cache_control` / billing pass-through verified).

### Changed

- **Stable-prefix-first prompt assembly (ADR-049 D1, #459)** — the verification prompt is restructured into stability-ordered segments: static head (role/instructions/rubric/focus) → evidence (ADR-042) → subject (file contents) → volatile tail. The snapshot SHA — previously the FIRST line, invalidating any provider prompt cache from byte zero on every round — now lives only in the tail. Segment boundaries (char offsets + token estimates) are exposed on the prompt-builder's render info for ADR-049 D2 cache-breakpoint placement. Byte-stability is golden-file-tested: two rounds of the same subject with different SHAs are byte-identical through the evidence segment. Intentional prompt drift: the ADR-042 evidence_none golden hash is regenerated (ordering contract — focus → evidence → code — preserved and test-pinned).

## [0.33.0] - 2026-07-03

**Documentation Usability Overhaul** — epic [#443](https://github.com/amiable-dev/llm-council/issues/443), from the 2026-07-03 documentation review. Ships the documented-but-missing API surfaces (docs-as-spec: the `consult_council` Python facade and `gate --tier`), fixes every doc that failed when executed, surfaces the v0.25–v0.32 feature set on the published site (which had frozen at ADR-038), and adds CI drift guards so docs currency is enforced like code currency.

### Added

- **Docs small-fixes batch + DoD process fix (#449)** — clean `llm_council.yaml.example` template (the root `llm_council.yaml` is the project's own dev config and was headered v0.15.0); `examples/eval_bridges/README.md` with prereqs + spend warning; the HTTP API now reports the real package version in Swagger (was hardcoded 1.0.0) with proper OpenAPI description/tags; METHODOLOGY↔GOVERNANCE cross-links + the full bench workflow in METHODOLOGY; bench/calibration `--help` text now shows the spend caps; epic DoD guidance updated to include the published docs site (the process hole that froze it at ADR-038).
- **Canonical env reference + CI docs-drift guards (#448)** — `docs/reference/environment-variables.md` documents all 95 environment variables the code actually reads (grouped by subsystem), and `tests/test_docs_drift.py` makes divergence a test failure: env reads missing from the reference, phantom documented vars (the #446 failure class — which immediately caught #446's own over-deletion of the real `FAST_PATH_*`/`ROLLBACK_*`/`SHADOW_*` vars), README phantom mentions, ADRs unreachable from the mkdocs nav, and guide snippets that fail to parse/import. Docs currency is now enforced like code currency (server-card/bench drift-test pattern).
- **Docs-site refresh — v0.25–v0.32 functionality surfaced (#447)** — mkdocs nav gains ADRs 039–048, the 2026-H2 roadmap (all five items now marked shipped), and the ADR-045 stateless audit; three NEW guides: Verification & CI Gating (tiers, `unclear_reason` routing, calibration, screening, evidence), Streaming (SSE event/envelope reference, token streaming, MCP progress), and Quality Benchmark (drift regression, quality-per-dollar, spend caps) with a nav home for the harness-published results page; the MCP guide documents all four tools (verify/audit were absent); landing-page features updated past 2025.
- **Critical documentation accuracy fixes (#446)** — the published quickstart and Python guide now use APIs that exist (the #444 facade; `run_full_council` examples corrected to its real list/dict shapes with ADR-011 cost access); `docs/api.md` installs the right package and documents the streaming, server-card, and Jury-Mode surfaces; the README install flow leads with `[mcp,secure]` + the silent-keychain warning + the `uv tool` path; MCP client-timeout guidance (MCP_TIMEOUT) added to README and the MCP guide; hardcoded tier model lists replaced with a `council_health_check` pointer. The env reference was audited against `unified_config`: **21 documented variables didn't exist** — four renamed to their real ADR-031 names, ADR-031 YAML-only knobs re-labelled with their YAML paths, and never-shipped rows removed (canonical generated reference lands with the #448 drift guards).
- **`gate --tier` + accurate bundled skills (#445)** — `llm-council gate` gains `--tier {quick,balanced,high,reasoning}` (tier-sovereign models/timeouts/input caps, matching the verify tool); `unclear_reason` and `confidence_calibrated` flow through both gate output formats via the shared formatter. All three bundled SKILL.md files now execute against the shipped CLI (invocations corrected to `llm-council gate`, phantom `--timeout` flag removed, version claims fixed) and council-verify documents the ADR-047 UNCLEAR routing table.
- **`consult_council` Python facade (#444)** — the API the published quickstart always documented now exists: `from llm_council import consult_council` returns a `CouncilResult` (`.synthesis`, `.metadata`, `.model_responses`, `.raw`) with MCP-tool-parity tier semantics (confidence → tier contract → tier-sovereign timeouts; unknown confidence falls back to `high`; unknown `verdict_type` raises — it changes the output contract, so it is never silently coerced). Docs-as-spec fix from the 2026-07-03 documentation review.

## [0.32.0] - 2026-07-03

**Council Quality Benchmark (ADR-048)** — epic [#421](https://github.com/amiable-dev/llm-council/issues/421). The core product claim becomes measurable: a governed golden dataset with drift regression, a quality-per-dollar configuration matrix from ADR-011 actuals ("when does deliberation pay?"), harness-regenerated results publication, and DeepEval/RAGAS bridges. Spend is capped per-run and per-month with honest unknown-cost accounting; CI never spends (mocked-council tests only; nightly workflow only).

### Added

- **Publication + eval bridges (ADR-048 P3, #420)** — `llm-council bench report --publish docs/bench-results.md` regenerates the results page FROM the harness output (reproducibility fields mandatory: dataset version, date, spend, methodology pointer — never hand-edited). Thin dependency-free adapters let external eval suites drive the council as a target: `make_council_eval_callable` (DeepEval-style prompt→answer) and `council_to_ragas_row` (synthesis as answer, stage-1 drafts as contexts), each with a round-trip example under `examples/eval_bridges/`.
- **Quality-per-dollar config matrix (ADR-048 P2, #419)** — `llm-council bench matrix --configs solo-members,council,graduated` runs the same dataset across configurations (each member solo, full council, ADR-044 graduated depth) and renders the empirical "when does deliberation pay?" table from ADR-011 actuals. Unknown/zero cost renders `n/a` (never a fabricated ratio); solo configs skip consensus score floors by design; one broken config never aborts the rest. Methodology + caveats in `bench/METHODOLOGY.md`.
- **Golden-dataset drift harness (ADR-048 P1, #418)** — `llm-council bench run|baseline|report` executes the versioned dataset (`bench/dataset/v1/`, 20 original items across four domains, governance doc included) against the council and checks expected-quality envelopes (any-of key-content groups + consensus score floors, never exact-string). Hard per-run spend cap (`LLM_COUNCIL_BENCH_MAX_USD`, $2 default) with graceful partial abort, month-to-date guard (`LLM_COUNCIL_BENCH_MONTHLY_USD`, $30 default) from persisted run artefacts, committed-baseline regression detection, exit codes 0/1/2, and a nightly (never per-PR) workflow with explicit caps. Harness fully unit-tested with mocked councils — zero live spend in CI.

## [0.31.0] - 2026-07-03

**Verifier Calibration & Judge Reliability (ADR-047)** — epic [#417](https://github.com/amiable-dev/llm-council/issues/417). The verify gate becomes trustworthy: UNCLEAR verdicts carry machine-readable causes, confidence is calibrated against observed outcomes (both values surfaced), a shadow-first screening judge cuts gate cost for easy changes, and reviewer agreement is decomposed for position-confound amplification. Everything additive; all behavior changes flag-gated default-off.

### Added

- **Reviewer-agreement decomposition (ADR-047 P4, #416)** — `llm-council bias-report --amplification` decomposes each session's reviewer agreement over the ADR-015/018 store: an `agreement_index` (share of score variance between models vs between reviewers) crossed with `position_alignment` (does the consensus track display order?). High agreement WITH high position alignment flags an amplification suspect — the council converged along the position confound, not quality. Strictly report-only (pure functions, no writes, no gating — test-pinned); ADR-015 small-N caveats apply.
- **Lightweight screening judge (ADR-047 P3, #415)** — opt-in verify pre-gate: a single quick-tier model scores the change against the rubric in seconds. `LLM_COUNCIL_SCREENING=off` (default, byte-identical — a screen adds a model call, so no free shadow) | `shadow` (screen + log every decision with scores to `.council/screening/decisions.jsonl`, full council always runs — measures the screen's own precision first) | `active` (short-circuits to a PASS-with-audit-note only on a unanimous ≥9 across all dimensions). Hard invariants, never tunables: blocking-capable requests (blocking evidence or security focus) and risk-glob paths (auth/security/crypto/payment) are NEVER screened; content cap 5K. Soft-fail: any screen error runs the full council.
- **Confidence calibration (ADR-047 P2, #414)** — `llm-council calibration-report` reproducibly analyzes the verify transcript corpus (`.council/logs`): the current corpus shows the anomaly the ADR predicted — 42/42 FAIL verdicts carry ZERO blocking issues at mean confidence 0.965. `--fit` fits a monotonic (isotonic/PAV) mapping from human dispositions (`.council/calibration/dispositions.jsonl`) and persists it; every VerifyResponse now carries `confidence_calibrated` alongside raw `confidence` (identity mapping until fitted). The PASS threshold consumes the calibrated value only behind `LLM_COUNCIL_CALIBRATED_CONFIDENCE` (default off — flag-off byte-identical, test-pinned).
- **UNCLEAR disambiguation (ADR-047 P1, #413)** — `VerifyResponse.unclear_reason` splits exit-code-2 into machine-readable causes: `infra_failure` (chairman call errored per #403 `error_status` — retry after checking billing/auth), `low_confidence` (deliberation completed below threshold — accept-and-audit per policy), `timeout` (ADR-040 global deadline — re-tier or reduce scope). Exit code stays 2 (compat, additive field); surfaced in the MCP verify output table with routing hints; `None` on pass/fail and on non-deliberated cap results (where the `error` marker governs).

## [0.30.0] - 2026-07-03

**Streaming Deliberation (ADR-046)** — epic [#412](https://github.com/amiable-dev/llm-council/issues/412). The 30–600s spinner becomes a live deliberation view: rich per-model SSE events in a versioned envelope, opt-in chairman token streaming that assembles the identical final result, per-reviewer MCP progress, and the enabling `council.py` split (101K→44K, below the Council review cap). Non-streaming paths are byte-identical throughout.

### Added

- **MCP progress surface (ADR-046 P3, #411)** — per-reviewer stage-2 progress ("<model> reviewed (n/N)") now reaches MCP `ctx.report_progress` (and the HTTP progress channel), wired only when a progress consumer exists — consumer-less runs stay byte-identical (test-pinned). `consult_council` and `verify` tool descriptions document the progress semantics.
- **Chairman token streaming (ADR-046 P2, #410)** — `/v1/council/stream?stream_tokens=true` streams the chairman's synthesis live as `synthesis.delta` events. The streamed path assembles the identical final result object as the non-streamed path (equality-tested); transport failure falls back silently to the regular call; cancellation propagates (never triggers a fallback double-call); streamed usage is reported as unknown per ADR-011 (the stream wire protocol carries no usage data) rather than fabricated. Default off — flag-off byte-identical.
- **Rich SSE stage events (ADR-046 P1, #409)** — the `/v1/council/stream` endpoint now emits per-model events as deliberation progresses: `stage1.response` (each model's answer as it lands), `stage2.review` (each peer review, with parsed ranking + `parse_ok`), `consensus.early_termination` (ADR-044), and `stage3.start` — every event wrapped in a versioned envelope (`v: 1`, `session_id`, `ts`, monotonic `seq`; additive-only). Terminal events keep their ADR-025 names (`council.complete`/`council.error`) for consumer compat. Non-streaming paths are byte-identical: the callbacks are wired only when a stream consumer is attached (test-pinned batch path). Also fixes a latent bug where the non-gateway query path passed `shared_results` positionally into `reasoning_params`.

### Changed

- **council.py split below the Council review cap (ADR-046 P0, #408)** — verbatim moves into `council_stages.py` (stage functions, 40K), `council_rankings.py` (ranking parse/Borda/shadow votes, 17K), and `council_usage.py` (shared constants + ADR-011 usage accounting, 4K), leaving `council.py` at 44K (was 101K). Full back-compat: `council.py` re-exports every moved name; patched-attr config semantics preserved; suite count identical. Unblocks self-review of ADR-046 streaming changes.

## [0.29.0] - 2026-07-03

**MCP 2026-07-28 Adoption (ADR-045)** — epic [#407](https://github.com/amiable-dev/llm-council/issues/407). Early, correct adoption of the MCP 2026-07-28 spec cycle: a durable Tasks core (SDK wiring gated on the stable v2 SDK), SEP-2127 Server Card discovery, and a stateless-deployment audit with a two-instance smoke suite. Post-spec re-checks tracked in [#425](https://github.com/amiable-dev/llm-council/issues/425). Also ships the #397 chairman error-surfacing fix.

### Added

- **Stateless-deployment audit + two-instance smoke (ADR-045 Phase 3, #406)** — full inventory of MCP-path state that outlives a request (`docs/adr-045-p3-state-inventory.md`): the durable `TaskStore` is the load-bearing cross-instance contract and is now pinned by a two-instance smoke suite (lifecycle split across instances, two-process concurrency, torn-read guard). Per-instance circuit breakers/metrics/caches are documented as deliberate (optimality, not correctness). One true defect fixed: the layer-event accumulator was unbounded in long-lived processes — now a ring buffer (`MAX_LAYER_EVENTS=1000`).
- **MCP Server Card (ADR-045 Phase 2, #405)** — public discovery metadata per SEP-2127, generated from the live FastMCP tool registry (drift-tested): served by the HTTP server at `/server-card` and `/.well-known/mcp/server-card.json`, printable via `llm-council server-card`, with a static `server-card.json` committed for registry submission. Validated against the experimental-extension RC schema; **re-check against the final schema after the MCP 2026-07-28 release**.
- **MCP Tasks core layer (ADR-045 Phase 1, #404)** — groundwork for the MCP 2026-07-28 Tasks primitive (long-running deliberations that survive client disconnects): a durable `TaskStore` under `.council/tasks/` (24h expiry, size-capped eviction, in-memory fallback), 128-bit capability task ids with no enumeration API, a `LLM_COUNCIL_MCP_TASKS` kill-switch, and SDK feature-detection. The MCP wiring itself is **blocked pending the stable SDK v2** (targeted 2026-07-28 alongside the spec; the current pin is `mcp<1.27`) — synchronous tool behaviour is byte-identical until then.

### Fixed

- **Stage-3 chairman failures no longer swallow the underlying error (#397)** — `stage3_synthesize_final` used `query_model`, which collapses every failure (billing 402, auth, rate-limit, timeout) into `None`, so the fallback emitted only 'Error: Unable to generate final synthesis.' During the 2026-07-02 OpenRouter billing outage this made an infra failure look like a dead chairman model. Stage 3 now uses the status-preserving call and surfaces the failure class and detail in the synthesis text (`… (auth_error: Payment required (402): …)`), in structured `error_status`/`error_detail` fields, and in a warning log.

## [0.28.0] - 2026-07-03

**Compute-Optimal Deliberation (ADR-044)** — epic [#394](https://github.com/amiable-dev/llm-council/issues/394). The write-only performance index (ADR-026 P3) and cost-per-quality signals (ADR-011 P3) now power adaptive routing: performance-aware selection, early consensus termination, and a graduated deliberation-depth cascade. Everything is **default-OFF**, flag-gated, and LayerEvent-audited (route receipts); flag-off behaviour is byte-identical. Supersedes draft ADRs 039 (LLMRouter) and 043 (Pareto Router).

### Added

- **Graduated deliberation depth (ADR-044 Phase 3, #392)** — a new `graduated_depth` module (default **OFF**, `LLM_COUNCIL_GRADUATED_DEPTH`) provides the compute-optimal cascade: a depth ladder single → mini-council(3) → full council with prefix-superset model sets, so shallow-pass responses are always reused and escalation only *adds* models. Escalation is gated on known-low consensus signals (CSS / verdict confidence; unknown signals never escalate), priced via the ADR-011 estimator, optionally vetoed by the opt-in `BudgetEnforcer` (auditable, never a silent downgrade), and emits `L2_DELIBERATION_ESCALATION`. Includes `merge_usage_summaries` for correct cost accounting across rungs. Shipped as a bounded decision engine + documented hook (`plan_escalation`) rather than hot-path rewiring.
- **Early consensus termination (ADR-044 Phase 2, #391)** — during Stage-2 peer review, once the leading response's Borda margin is mathematically unassailable given the reviewers still outstanding, the remaining reviewer calls can be cancelled (flag `LLM_COUNCIL_EARLY_CONSENSUS`, default **OFF**). Off = **shadow mode**: the would-have-terminated point and estimated cost saved (from ADR-011 history) are logged so savings are measurable before enabling. Active terminations emit an auditable `L3_EARLY_CONSENSUS_TERMINATION` LayerEvent (votes saved, reviewers cancelled, est. cost saved); usage aggregation for completed reviewers is unaffected and dissent extraction still runs.
- **Performance-aware model selection (ADR-044 Phase 1, #390)** — the internal performance index (ADR-026 P3, previously write-only) now optionally blends into candidate quality scores during tier selection: `w·live + (1−w)·static` with `w` stepped by the index's confidence tier (0.3/0.6/0.8; cold start stays fully static). **Default OFF** (`LLM_COUNCIL_PERFORMANCE_SELECTION`); flag-off behaviour is byte-identical. When blending changes the selected model set, an auditable `L2_PERFORMANCE_SELECTION_APPLIED` LayerEvent records the static vs blended selections (route receipt). Soft-fail: tracker errors never affect selection.

## [0.27.1] - 2026-07-02

Tech-debt cleanup, part 2 (epic #382): internal perf + a scoring fix for the opt-in cost-aware ranking, and the `verification/api.py` module split — no public API changes.

### Changed

- **`verification/api.py` split into submodules (#380)** — the ~90K module now delegates to `verification/constants.py` (tier caps, extension whitelists, timeouts), `verification/schemas.py` (request/response models + validation patterns), `verification/evidence_render.py` (ADR-042 evidence budgeting/rendering + input-metrics helpers), and `verification/file_ops.py` (git snapshot + file-fetching operations). All moved names are re-exported from `verification.api` verbatim for backward compatibility; behaviour is unchanged (verbatim moves, full suite green). `api.py` drops to ~39K — back under the Council review cap, so future changes to the verify pipeline are reviewable whole.

### Fixed

- **Cost data no longer penalizes ranking (#384 review)** — in the opt-in cost-aware scoring, a raw min-max normalization sent the lowest value-for-money model to 0.0 while unknown-cost models kept their raw quality (having cost data acted as a penalty). Quality-per-cost is now rescaled onto the cost-known cohort's own quality range: value-for-money reorders models within their cohort's span and never drops one below its quality floor.
- **Cost-aware scoring no longer does N+1 store reads (#384)** — `get_all_cost_aware_scores` (opt-in, ADR-011 Phase 3) read the JSONL performance store once per model via `get_model_index`; it now reads the store once and groups records by model — bounded reads and a single consistent snapshot for the quality-per-cost pass. New `_index_from_records` helper aggregates from already-loaded records; `get_model_index` behaviour unchanged.

## [0.27.0] - 2026-07-02

Follow-up tech-debt cleanup (epic #382): the OpenRouter gateway now surfaces reasoning traces and streams for real, plus performance-tracker correctness fixes.

### Added

- **OpenRouter gateway: reasoning trace + real streaming (#375)** — `GatewayResponse` now carries `reasoning_details` (o1/o3/deepseek-r1 reasoning traces were captured but dropped on the gateway path), and `complete_stream` now performs a true SSE stream yielding incremental content deltas instead of buffering the whole response into one chunk.

### Fixed

- **Performance tracker minor debt (#377)** — `record_session` now stamps its `session_id` onto every metric as the authoritative id (the parameter was previously unused) and no longer mutates the caller's objects; the decay weight clamps future-dated timestamps; clarified that `get_quality_score`'s 0–100 scale (selection-facing) vs `get_all_model_scores`' 0–1 scale (percentile math) is intentional, and that latency percentiles are intentionally unweighted.

## [0.26.0] - 2026-07-02

Follow-up & tech-debt cleanup from the ADR-011 cost-accounting epic (batched as [#373](https://github.com/amiable-dev/llm-council/issues/373)): one additive enhancement (token/cost in `VerifyResponse`) plus correctness fixes to the OpenRouter gateway, the performance tracker, and the reasoning path.

### Added

- **Token/cost in `VerifyResponse` (ADR-011 Phase 2 follow-up, #366)** — `verify` now surfaces per-run token and cost totals (`prompt_tokens`, `completion_tokens`, `total_tokens`, `cost_usd`, `cost_known`, `cached_tokens`) under `input_metrics`, sourced from the council usage summary. `cost_known` distinguishes a genuine $0 from unknown cost; the fields are omitted entirely when usage is unavailable.

### Fixed

- **`reasoning_params` no longer dropped in `query_models_with_progress` (#365)** — the progress-callback query path (used by the council) now threads `reasoning_params` through to each model call, matching `query_models_parallel` and the gateway path (ADR-026). Reasoning-effort injection was previously silently lost on this path.
- **Performance tracker correctness (#370)** — (1) `get_quality_percentile` now excludes the model itself from its own ranking (self-inclusion inflated the rank by 1/N and biased the ADR-029 graduation gate); (2) `_calculate_decay_weight` docstring corrected — `decay_days` is an e-folding time-constant, not a half-life (behaviour unchanged); (3) documented the intentional 0–1 (`get_all_model_scores`) vs 0–100 (`get_quality_score`) scale split and the intentionally-unweighted parse-success rate.
- **OpenRouter gateway correctness (#367)** — (1) the API key is no longer frozen at import: `OpenRouterGateway` resolves it per-request via the ADR-013 chain, so a request-scoped BYOK key is honored (was silently bypassed); (2) null response `content` (e.g. a tool-call-only turn) is coerced to `""` so downstream never sees `None`; (3) `tool_calls`/`tool_call_id` are now propagated in message conversion instead of being silently dropped.

## [0.25.0] - 2026-07-01

**Cost and token accounting (ADR-011)** — a four-phase epic ([#359](https://github.com/amiable-dev/llm-council/issues/359)) that makes LLM spend transparent and optimizable: capture & surfacing (Phase 1), OpenTelemetry-standard observability (Phase 2), cost-per-quality optimization (Phase 3), and an opt-in budget gate (Phase 4). Everything is additive and backward-compatible — new behaviour is opt-in or soft-fail, and the council never fails a request because of cost accounting.

### Added

- **Opt-in budget enforcement (ADR-011, Phase 4)** — a new `budget/` module (DEFAULT OFF) adds a pre-query `CostEstimator` (low/expected/high USD estimate from per-model cost history) and a tiered `BudgetEnforcer`: `STRICT` rejects if even the high estimate exceeds the budget, `BALANCED` rejects on the expected estimate (warns on high), `PERMISSIVE` warns only. Between stages it can abort **gracefully** (returning partial results) but never aborts a completion in flight (ADR-040). Every reject/warn/abort emits an auditable `L1_BUDGET_DECISION` LayerEvent — budget never causes a silent tier change (ADR-024). Enable with `LLM_COUNCIL_BUDGET_ENFORCEMENT=true` and `LLM_COUNCIL_BUDGET_MODE=strict|balanced|permissive`.

- **Cost-per-quality optimization (ADR-011, Phase 3)** — the internal performance index now carries per-model cost (`ModelSessionMetric.cost_usd`, `ModelPerformanceIndex.mean_cost_usd`) and derives a **Borda-per-dollar** value signal (`quality_per_cost`). A new **opt-in** cost-aware ranking (`InternalPerformanceTracker.get_all_cost_aware_scores`) is byte-for-byte identical to plain quality scoring unless `LLM_COUNCIL_COST_AWARE_SELECTION=true` — the single audited path by which cost may influence model selection; unknown-cost models keep their quality score (never penalized for missing data). Cost is recorded from the council's per-model usage (only when actually reported), and unknown costs are excluded from the mean rather than counted as $0.

- **Cost/token observability (ADR-011, Phase 2)** — the council now emits per-model token and cost metrics through the existing metrics adapter (ADR-030) using **OpenTelemetry GenAI semantic conventions** (`gen_ai.client.token.usage` histogram tagged `gen_ai.token.type`/`gen_ai.request.model`, plus a `llm_council.cost.usd` gauge), so any OTLP sink (PostHog, Grafana, Datadog) ingests them with zero custom mapping. Emission is soft-fail (never affects a run). Ships `examples/observability/` — an OTel-Collector compose overlay (Prometheus + Grafana, OTLP export to PostHog), a Grafana dashboard, and collector/prometheus configs. Enable with `LLM_COUNCIL_METRICS_ENABLED=true` + `LLM_COUNCIL_METRICS_BACKEND=prometheus`.
- **Cost and token accounting (ADR-011, Phase 1)** — the council now captures and reports USD cost alongside tokens. A per-gateway `CostResolver` (`gateway/cost_resolver.py`) stamps `cost_usd` + a `cost_source` provenance tag onto every call — `provider` ground-truth for OpenRouter/Requesty (capturing the previously-discarded inline `usage.cost`), `registry_estimate` from `registry.yaml` pricing for Direct APIs, and `local_zero` for Ollama — so an estimate is never presented as a bill. `metadata["usage"]` now carries `{by_stage, by_model, total}` with `cost_usd`/`cached_tokens` (per-model uses reviewer-primary attribution), exposed as a typed, OpenAPI-documented `usage` field on the HTTP `CouncilResponse` and as a progressive-disclosure **Cost & Tokens** summary in MCP `consult_council` (one line by default; full per-model/per-stage breakdown only under `include_details`). The MCP fallback path (`run_council_with_fallback`) now aggregates usage into metadata too (previously absent — the MCP surface had no token data). Cost accounting is soft-fail and never breaks a council run. Surfacing token/cost in `VerifyResponse` is deferred to a follow-up (verification telemetry, ADR-041).

## [0.24.45] - 2026-06-16

Verify-gate robustness pass, from a real epic-loop session that "kept reporting council timeouts." Investigation of the live transcripts and `.council/logs` found the council server healthy — the pain was four distinct verify-layer defects conflated as "timeouts". All four are fixed here.

### Fixed

- **`verify` no longer crashes with `bad operand type for unary -: 'str'`** ([#354](https://github.com/amiable-dev/llm-council/issues/354)) — `detect_score_rank_mismatch` (`council.py`) sorted candidate labels with `key=lambda x: -scores.get(x, 0)`. `scores` is `Dict[str, Any]` populated from untrusted model output; when a model emits a score as a string (`"9"`, `"N/A"`, `""`) the unary minus raised `TypeError` and aborted the entire verification with **no verdict produced** (the intermittent, input-size-correlated "internal crash" seen in real usage). Scores are now coerced via a new `_coerce_score()` helper — numeric values pass through, non-numeric sort lowest, nothing raises.
- **`verify` no longer reports FAIL/UNCLEAR for changes the council approved** ([#355](https://github.com/amiable-dev/llm-council/issues/355)) — two compounding bugs in the verdict layer. (1) The pipeline already obtains the chairman's **structured BINARY verdict** (`verdict_result` from `stage3_synthesize_final`, ADR-025b) but `build_verification_result` discarded it and re-derived the verdict with a naive prose regex that fires on *negated* mentions ("no **failures**", "**critical** issues resolved") — across 44 persisted real runs only 1 passed despite frequent unanimous approvals. The structured verdict is now authoritative; regex extraction is a fallback only. (2) `extract_blocking_issues` matched the bare word `CRITICAL|MAJOR|MINOR` anywhere in prose (`[:\s]+`), so approval text like "the critical issues have been resolved" and "No blocking issues were identified" was fabricated into `CRITICAL` blockers that drove false gate failures. It now requires a genuine line-anchored, colon-delimited marker (`- **CRITICAL**: …`).
- **Verify timeout budget raised so the chairman stage is not starved** ([#356](https://github.com/amiable-dev/llm-council/issues/356)) — `VERIFICATION_TIMEOUT_MULTIPLIER` is now `2.0` (was `1.5`), so the global deadline becomes `balanced` 180s / `high` 360s (was 135s / 270s). On a slow day the `balanced` tier could spend its entire 135s on stage 1 (~62s) + stage 2 (~73s), so stage 3 — the chairman go/no-go — never ran and the gate timed out with **no verdict**, which the MCP client timeout could not fix (the bottleneck was the server's own deadline). The extra headroom lets synthesis complete. Additionally, when stage 3 *is* still starved, the timeout path now **salvages an advisory signal** — the rubric scores and reviewer-agreement confidence recovered from the completed peer-review stage — instead of returning a bare `unclear`/`0.0` (the verdict stays `unclear` since no chairman decision was reached, but the caller gets something actionable).
- **Timeout and input-cap verifications are now persisted to `.council/logs`** ([#356](https://github.com/amiable-dev/llm-council/issues/356)) — the input-cap and `asyncio.TimeoutError` early-return paths returned a result without ever calling `store.write_stage(..., "result", …)`, so timeouts (the dominant real-world failure mode) left **no `result.json`** and were un-investigable after the fact. Both paths now persist via a best-effort `_persist_result_safe()` (a store error never escalates a degraded result into a hard failure).

- **Test suite is compatible with Starlette 1.x** — the unbounded `fastapi>=0.100.0` dependency now resolves to FastAPI 0.137 / Starlette 1.3, where `include_router` produces a nested `_IncludedRouter` route object without a top-level `.path`. Several tests introspected routes with `[route.path for route in app.routes]`, which raised `AttributeError` and turned CI red (the app itself is fine — TestClient integration tests pass on Starlette 1.x). Replaced with a recursive flatten helper that works on both 0.x and 1.x route trees. Surfaced while landing this release; orthogonal to the verdict-layer fixes.

### Changed

- **Input-cap rejection is now a distinct, non-verdict signal** ([#357](https://github.com/amiable-dev/llm-council/issues/357)) — an over-cap payload (e.g. 31K chars at the 30K `balanced` limit) previously returned `verdict="unclear"`/`exit_code=2`, indistinguishable from a deliberated UNCLEAR. Automation that treats UNCLEAR as "accept & proceed" (e.g. epic-loop) would therefore let an **unreviewed oversized input silently pass the gate**. The result now carries `error="input_too_large"` (surfaced on `VerifyResponse`), and the formatted output renders a distinct **"INPUT TOO LARGE — the council did not run"** banner instead of a verdict.

## [0.24.44] - 2026-06-02

### Fixed

- **`verify` no longer crashes when the chairman synthesis is empty/None** — `extract_verdict_from_synthesis` and `extract_blocking_issues` read the synthesis via `stage3_result.get("response", "")`, but the `"response"` key is normally present with a `None` value (e.g. a reasoning-only model returning null content, or a partial/timed-out stage 3), so the `""` default never applied. `None.upper()` / `re.finditer(pattern, None)` then raised `AttributeError: 'NoneType' object has no attribute 'upper'` (surfaced to MCP callers as a generic crash), instead of degrading to an `"unclear"` verdict the way a *missing* key already did. Both extractors now coalesce a missing/None synthesis to `""`. Regression tests added in `tests/unit/verification/test_verdict_extractor.py`.
- **`council_health_check` now reports the real API-key source** — `key_source` showed `"unknown"` whenever the key came from the macOS Keychain (ADR-013), because `mcp_server._get_key_source()` only checked the `OPENROUTER_API_KEY` env var. It now delegates to `unified_config.get_key_source()`, which tracks the actual resolution path, so a keychain-resolved key reports `"keychain"` (env still reports `"environment"`). Cosmetic only — key resolution itself already worked.

## [0.24.43] - 2026-06-02

### Fixed

- **Health check no longer reports a spurious "error" from a retired probe model** — `council_health_check` (and the OpenRouter / Requesty / direct gateway `health_check()` methods) probed connectivity with a hardcoded `google/gemini-2.0-flash-001`, which has since been retired from OpenRouter and now 404s. The probe failure surfaced as a health-check `error` / `ready: false` even when the council itself was perfectly healthy. The probe model is now a single shared constant `DEFAULT_HEALTH_CHECK_MODEL` in `gateway/base.py` (set to the current, cheap, GA `google/gemini-2.5-flash-lite`) referenced by all four call sites, so the next retirement is a one-line update instead of five scattered literals. The direct gateway's native-API probe ids were refreshed too (`claude-3-5-haiku-20241022` → `claude-haiku-4-5`, `gemini-2.0-flash-001` → `gemini-2.5-flash-lite`).
- **Broken model in the `high` / `reasoning` / `frontier` tier pools** — those pools (and their code-level defaults in `tier_contract.py` / `unified_config.py`) referenced `deepseek/deepseek-v3.2-speciale`, which does not exist on OpenRouter and would fail at request time. Replaced with current DeepSeek models (`deepseek-v4-pro` for high/frontier, the reasoning-specialised `deepseek-r1` for reasoning).

### Changed

- **Tier model pools refreshed against the live OpenRouter catalogue (2026-06-02)** — every tier pool model was cross-checked against `https://openrouter.ai/api/v1/models`; all 20 pool entries plus the health probe now resolve both in the bundled registry and live on OpenRouter. Changes: `quick`/`balanced` move from the `gemini-3.1-flash-lite-preview` preview to the GA `gemini-3.1-flash-lite`; `high`/`reasoning`/`frontier` bump Anthropic from `claude-opus-4.7` to the newest `claude-opus-4.8` (same price); `frontier` bumps OpenAI to `gpt-5.5-pro`. Tier aggregators and the default council model list were updated to match. Registry (`models/registry.yaml`) bumped to v1.3 with `gpt-5.5-pro`, `claude-opus-4.8`, `gemini-3.1-flash-lite` (GA), `gemini-2.5-flash-lite`, and `deepseek-v4-pro` added; retired `gemini-2.0-flash-001` and non-existent `deepseek-v3.2-speciale` removed; stale `claude-opus-4.7` pricing corrected to live values.

## [0.24.42] - 2026-05-26

### Fixed

- **`consult_council` docstring no longer hides the `reasoning` tier** ([#347](https://github.com/amiable-dev/llm-council/pull/347)) — the MCP tool schema for `confidence` is plain `string` with no enum, so the docstring is the only signal an LLM caller gets about valid values. Since 4a4234d (Dec 2025, ADR-012 Section 5) the runtime has accepted `"reasoning"` and routed it to the 600s/300s tier budget, but the docstring still advertised only `"quick" / "balanced" / "high"` with stale pre-ADR-012 duration estimates (`high (~45s)` vs the actual 180s server budget). An LLM consumer of the MCP tool (e.g. a fresh Claude Code instance) reading the schema would correctly conclude reasoning wasn't an option. `verify` and the bundled `council-verify` / `council-review` skills already documented the tier correctly; only `consult_council` was out of sync. The docstring now lists all four runnable tiers (`quick` / `balanced` / `high` / `reasoning`) with their real server budgets and per-model timeouts, and explicitly notes that unknown values silently fall back to `"high"`.

### Added

- **MCP client timeout guidance for slow tiers** ([#347](https://github.com/amiable-dev/llm-council/pull/347)) — new "Configuring MCP Client Timeouts" section in [`docs/integrations/index.md`](docs/integrations/index.md). The council's `high` and `reasoning` tiers can take 3–10 minutes when frontier reasoning models review large inputs (e.g. multi-thousand-line ADRs). MCP clients have their own transport-layer timeout that is **independent of the server's tier budget** — Claude Code's default is around 60s. If the client times out first, callers see "MCP layer timeout" errors even though the council is still working. ADR-012 §419 explicitly chose not to fix this server-side ("We don't control client-side timeouts") and issue [#327](https://github.com/amiable-dev/llm-council/issues/327) has hard data (Stage 1 alone took 652s at high tier on a large input, killed by the client transport). The new section gives an explicit tier→`MCP_TIMEOUT` mapping (`quick` 60000ms, `balanced` 120000ms, `high` 300000ms, `reasoning` 900000ms) and a concrete `.mcp.json` env block. The `consult_council` docstring also carries an inline note pointing callers to this requirement.

## [0.24.41] - 2026-05-26

### Added

- **ADR-043: OpenRouter Pareto Router integration** ([#339](https://github.com/amiable-dev/llm-council/pull/339)) — adds `openrouter/pareto-code` as an optional council seat for coding-focused sessions. The Pareto Router auto-selects a coding model from the quality/cost frontier maintained by Artificial Analysis benchmarks. `min_coding_score` maps to council tiers: quick=0.2, balanced=0.5, high=0.8, reasoning=0.9, frontier=default. Built-in fallback cascading aligns with ADR-023. Three-phase rollout per the ADR: this release implements Phase 1 (integration); Phase 2 (observe Pareto selections + peer review scores) and Phase 3 (expand) follow. Extends ADR-022/023/028. ADR document is in Draft status pending council review; the implementation is shipped behind tier-pool configuration so it's opt-in.

### Fixed

- **`[mcp]` extra no longer ships a broken MCP server** ([#344](https://github.com/amiable-dev/llm-council/issues/344), [#345](https://github.com/amiable-dev/llm-council/pull/345)) — `pip install 'llm-council-core[mcp]'` previously produced a non-functional server: `mcp_server.py` transitively imports `fastapi` via `llm_council.verification.api`, but the `[mcp]` extra declared only `mcp>=1.22.0` (no fastapi / uvicorn). Fresh installs surfaced as `ModuleNotFoundError: No module named 'fastapi'`. Three related fixes: (1) `[mcp]` now transitively depends on `[http]` so fastapi / uvicorn track `[http]`'s versions (follows the existing `[all]` transitive-extras pattern); (2) `mcp` upper-pinned to `<1.27` — mcp 1.27.x has breaking API changes from 1.25.x that prevent `mcp_server.py` from importing; (3) `serve_mcp()` now surfaces the real `ImportError` in its error path so future regressions report the actual missing module instead of always blaming `[mcp]`.

## [0.24.40] - 2026-05-16

### Fixed

- **Verify no longer silently amputates large files to 15K chars** ([#342](https://github.com/amiable-dev/llm-council/issues/342)) — `_fetch_file_at_commit_async` clamped every single file to `MAX_FILE_CHARS = 15000` regardless of the active tier's char budget, and `_fetch_files_for_verification_async_with_metadata` then discarded the per-file `truncated` boolean without surfacing it on `VerifyResponse`. End-to-end symptom: a 56,093-char ADR reviewed at the `reasoning` tier (50K budget) reached reviewers as 15,942 chars; reviewers noticed (and said so in their text) but the caller saw `expansion_warnings: null` and a confident verdict. Two-part fix: (1) `_fetch_file_at_commit_async` now accepts a `max_file_chars` parameter and `_fetch_files_for_verification_async_with_metadata` derives it from `TIER_MAX_CHARS[tier]` — at reasoning tier, a single 50K file is now fully readable; per-batch budget scales the same way. (2) Per-file truncation produces a structured `expansion_warnings` entry (`"file '<path>' truncated at N chars (<tier> tier per-file budget)"`) so the caller has a non-textual signal that the review was partial. Backward compat: `_fetch_file_at_commit_async(snapshot_id, path)` without `max_file_chars` still defaults to the legacy 15K constant; the legacy `_fetch_files_for_verification_async` wrapper still works without specifying a tier. The bug had been latent since ADR-040 introduced `TIER_MAX_CHARS` — the per-file inner cap was sized for a multi-file world and never refactored when single-file ADR review became the common case.

## [0.24.39] - 2026-05-13

### Fixed

- **Verify snapshot resolver no longer silently returns empty content** ([#340](https://github.com/amiable-dev/llm-council/issues/340)) — when `target_paths` couldn't be resolved at the given `snapshot_id` (e.g. commit not present in the daemon's local checkout, push-replication race, paths missing at that commit), `run_verification` previously sent a boilerplate-only prompt (~916 chars) to the council and returned UNCLEAR. Skill rules told callers to "accept and move on", making the bug undetectable end-to-end. Three compounding defects fixed: (1) `_build_verification_prompt` now uses the metadata-aware fetch variant — `expansion_warnings` / `expanded_paths` / `paths_truncated` are no longer discarded; they're surfaced on `VerifyResponse` for every call. (2) When non-empty `target_paths` resolves to zero files, the endpoint raises `SnapshotResolutionError` → HTTP 422 with `{error: "snapshot_resolution_failed", snapshot_id, unresolved_paths, expansion_warnings}` (the MCP wrapper mirrors the same shape, parallel to `BlockingEvidenceTooLarge`). Partial resolution still produces a verdict — the warnings just show up on the response. (3) `_get_git_object_type` and `_git_ls_tree_z_name_only` now log git's stderr at WARN with `snapshot_id` + `path` instead of swallowing it under bare `except Exception: pass`, so operators can diagnose missing-fetch / unknown-revision cases.

## [0.24.38] - 2026-05-13

### Fixed

- **Bundled skills synced** ([#338](https://github.com/amiable-dev/llm-council/pull/338)) — `.github/skills/` (dev copy) and `src/llm_council/skills/bundled/` (shipped copy) had drifted across all three bundled skills:
  - `council-verify`: ADR-042 evidence content (Evidence section + `references/evidence.md` + compatibility bump to `>= 2.1`) was missing from bundled — introduced in v0.24.37.
  - `council-review`: ADR-040 timeout-behavior section + `completed_stages`/`timeout_fired` schema fields were never synced to bundled (pre-existing drift, surfaced by the new regression test).
  - `council-gate`: same ADR-040 timeout-handling section missing from bundled (pre-existing drift).
  Synced all three bundled copies to match the dev copies. Added `tests/unit/test_bundled_skills_in_sync.py` as a regression guard — fails on any future drift between the two trees, with an error message that tells the editor exactly how to fix it. Users who ran `llm-council install-skills` from any version up to v0.24.37 should upgrade to v0.24.38 and re-install to get the up-to-date skill content.

## [0.24.37] - 2026-05-13

### Added

- **ADR-042: Verify evidence injection** ([#336](https://github.com/amiable-dev/llm-council/issues/336)) — pre-computed analysis output from upstream tools (linters, slop detectors, custom checkers) can now be passed to verify calls via a new optional `evidence` parameter on `POST /v1/council/verify` and the MCP `verify` tool. Each item carries `source`, `format` (markdown/json/text), `content`, `strength` (informational/blocking), and optional `evidence_id`. Council renders evidence inside `<evidence_item>` XML-sentinel wrappers with tilde-fenced bodies (prevents prompt-injection via heading collisions and fence escapes). The Chairman synthesis prompt is extended to require a fenced JSON `evidence_dispositions` block with a `status` enum (`acknowledged | confirmed | rejected | unresolved | not_reviewed_due_to_budget | parser_error`). `VerifyResponse` gains `evidence_summary` (one disposition per submitted item, including dropped-by-budget) and `evidence_warnings` (structured budgeting notes). A new `evidence.json` transcript artefact is persisted alongside `request.json`/`stage[1-3].json`/`result.json`. `input_metrics` gains evidence-specific counters; raw source/version strings are intentionally kept out of telemetry dimensions (cardinality hygiene). Oversized blocking evidence triggers a structured HTTP 422 (and a mirrored MCP error blob) rather than being silently dropped. Backward compatible — `evidence=None` produces byte-identical prompts to pre-ADR-042 behaviour (locked by a golden hash regression test). See [docs/adr/ADR-042-verify-evidence-injection.md](docs/adr/ADR-042-verify-evidence-injection.md) for the design and [docs/adr/ADR-042-implementation-spec.md](docs/adr/ADR-042-implementation-spec.md) for the prescriptive spec.

## [0.24.36] - 2026-04-24

### Fixed

- **Security Scanning workflow repaired** ([#332](https://github.com/amiable-dev/llm-council/pull/332)) — two unrelated failures had been blocking the `Security Scanning` status badge since mid-March:
  - `aquasecurity/trivy-action@0.34.2` no longer resolved. The original unprefixed tags (`0.0.1`–`0.34.2`) were deleted during remediation of the March 2026 trivy-action supply chain compromise ([CVE-2026-33634](https://github.com/aquasecurity/trivy/security/advisories/GHSA-69fq-xp46-6x23)) and republished with a `v` prefix. Bumped to `v0.36.0` (published 2026-04-22, post-remediation) and pinned to commit SHA for supply-chain robustness.
  - Gitleaks kept flagging a historical OpenRouter key in commit `b8ad10d` (tagged in v0.3.0, Dec 2025). Key already revoked; added a commit-level allowlist entry so scheduled scans pass.
- **Supply chain exposure assessment:** No exposure. Last successful Trivy run was 2026-03-12, seven days before the 12-hour attack window on 2026-03-19. No master pushes occurred during or after the window until this fix, so no malicious trivy-action code ever reached a runner.

## [0.24.35] - 2026-04-23

### Changed

- **April 2026 model refresh** — refreshed tier defaults to incorporate newly-available models:
  - **Claude Opus 4.6 → 4.7** in `high`, `reasoning`, and `frontier` tier pools + aggregators. Opus 4.7 (GA on OpenRouter since Apr 16, 2026) ships a 13% coding-benchmark lift over 4.6, 3× vision resolution, and a 1M context window. Pricing unchanged per Anthropic.
  - **Balanced tier aggregator and pool: `gpt-5.3-chat` → `gpt-5.4-mini`** — newer model, 400K context (was 128K), ~57% cheaper input / 68% cheaper output, with reasoning support.
  - Updated `CouncilConfig.models` default, `TIER_AGGREGATORS`, `_DEFAULT_TIER_MODEL_POOLS`, and `llm_council.yaml`.

### Added

- **Registry entries** in `src/llm_council/models/registry.yaml`:
  - `anthropic/claude-opus-4.7` (FRONTIER, 1M ctx, $15/$75 per 1M)
  - `openai/gpt-5.4-mini` (STANDARD, 400K ctx, $0.75/$4.50 per 1M, reasoning)
  - `openai/gpt-5.4-nano` (ECONOMY, 400K ctx, $0.20/$1.25 per 1M, reasoning)
  - Older entries retained for backwards compatibility.

## [0.24.34] - 2026-03-12

### Fixed

- **Concurrent verify shotgunning** ([#327](https://github.com/amiable-dev/llm-council/issues/327)) — agents fired 4 verify calls within 15 seconds with progressively fewer files, overwhelming the MCP server. Replaced "Handling Verdicts" with stricter "Rules" section: one call at a time, one call per commit, no scope-reduction retries.

## [0.24.33] - 2026-03-12

### Fixed

- **Calling agents stuck in verify retry loops** ([#327](https://github.com/amiable-dev/llm-council/issues/327)) — agents retried FAIL/UNCLEAR verdicts instead of fixing code, burning 26+ minutes on unchanged snapshots. Added "Handling Verdicts" section to council-verify skill with explicit PASS/FAIL/UNCLEAR action guidance and a "never retry same snapshot" rule.

## [0.24.32] - 2026-03-11

### Fixed

- **Verification timeouts on large code inputs** ([#327](https://github.com/amiable-dev/llm-council/issues/327)) — default tier `high` used frontier models (opus-4.6, gpt-5.4-pro) that took 600+ seconds on 25K+ token inputs, exceeding the 270s global deadline. Changed default to `balanced` (mid-tier models, 90s deadline). Added tier selection guidance to skill based on content size and criticality.

## [0.24.31] - 2026-03-08

### Added

- **ADR-041: Verification telemetry wiring** - Wire existing performance tracking infrastructure into verification pipeline
  - Per-stage timing (`stage1_elapsed_ms`, `stage2_elapsed_ms`, `stage3_elapsed_ms`) captured in verification results and transcripts
  - Total elapsed time, global deadline, and `budget_utilization` ratio for timeout tuning
  - `input_metrics` (`content_chars`, `tier_max_chars`, `num_models`, `num_reviewers`, `tier`) for input size correlation analysis
  - Timing data preserved on timeout via `partial_state` and `finally` blocks
  - `persist_session_performance_data()` wired to verification pipeline (ADR-026 Phase 3 no longer dead code)
  - Performance tracker failures isolated from verification results (telemetry never fails verification)
  - `VerifyResponse` schema extended with optional `timing` and `input_metrics` fields

## [0.24.29] - 2026-03-07

### Fixed

- **ADR-040: Verification timeout guardrails** - Fix verify/review tools hanging for 10-57 minutes
  - **Bug fix**: `stage2_collect_rankings()` now accepts `timeout` and `models` params, honoring tier contract instead of defaulting to 120s and global config models
  - **Bug fix**: `stage3_synthesize_final()` now accepts `timeout` param, passed through to `query_model()`
  - **Global timeout**: `run_verification()` wraps pipeline in `asyncio.wait_for()` with deadline derived from `tier_contract.deadline_ms * 1.5`
  - **Partial results**: On timeout, returns `partial=True, timeout_fired=True` with `verdict=unclear` instead of hanging indefinitely
  - **Input size guardrails**: Per-tier character limits (quick: 15K, balanced: 30K, high/reasoning: 50K) reject oversized inputs with helpful error
  - **Pre-flight info**: First progress callback includes tier, content size, model count, and deadline estimate
  - **Enhanced Stage 2 progress**: Per-model progress reporting during peer review (total_steps now includes stage2 models)
  - **Formatting**: Both full and compact verification formatters now surface timeout/partial indicators

## [0.24.22] - 2026-02-06

### Changed

- **Model Upgrade**: Replaced `anthropic/claude-opus-4.5` with `anthropic/claude-opus-4.6` across all configurations
  - Updated tier pools (high, reasoning, frontier) in `unified_config.py`
  - Updated tier aggregators in `tier_contract.py`
  - Updated model registry (`registry.yaml`)
  - Updated `llm_council.yaml` user-facing config
  - Updated all documentation (README, ADRs, blog posts, getting-started guide)
  - Closes #323

## [0.24.21] - 2026-01-30

### Security

- **CRITICAL: Remove API key exposure in health check** (CVE pending)
  - Removed `key_preview` field that exposed first 20 characters of API key
  - Removed `working_directory` debug field from health check response
  - Health check result is returned to MCP clients (LLMs), so partial keys were being sent to models
  - **Action required**: Users should rotate their OpenRouter API keys if they used `council_health_check()`

## [0.24.20] - 2026-01-21

### Changed

- **Default Council Model**: Replaced `openai/gpt-5.2-pro` with `openai/gpt-5.2` in all tier pools
  - Reasoning tier now uses `gpt-5.2` instead of expensive `gpt-5.2-pro`
  - Frontier tier now uses `gpt-5.2` instead of `gpt-5.2-pro`
  - Default council models list updated
  - Cost reduction while maintaining quality (both are frontier-tier models)

## [0.24.19] - 2026-01-16

### Fixed

- **Cold Start Protection**: Added `min_samples` config (default: 10) for rollback metrics
  - Prevents false 100% rate from first failure (1/1 = 100% triggering immediate rollback)
  - Rate calculation returns 0.0 until minimum sample threshold is met
  - New env var: `LLM_COUNCIL_ROLLBACK_MIN_SAMPLES`

## [0.24.18] - 2026-01-16

### Fixed

- **Metrics Load Error Handling**: Added logging for corrupted metrics file recovery
  - Logs warning with file path and error details via `logging.warning()`
  - Documents "fail-safe" design: empty metrics = no thresholds breached = fast path stays enabled
  - Graceful degradation when historical data is unavailable

## [0.24.17] - 2026-01-16

### Fixed

- **Rollback Monitoring Enabled Flag**: Added proper `enabled` checks
  - `record()` now skips recording when monitoring is disabled
  - `check_thresholds()` returns False immediately when disabled
- **RollbackConfig.from_env()**: Now loads all parameters from environment
  - Added: `error_multiplier`, `wildcard_timeout_threshold`
  - Previously only loaded `enabled` and `window_size`
- **File Locking Documentation**: Clarified atomic replacement design
  - `_truncate_file()` uses atomic `os.replace()` (no lock needed)
  - File locking applies to `_load()` and `_save_record()` only

## [0.24.16] - 2026-01-16

### Fixed

- **Duplicate SSE Events**: Removed `DELIBERATION_START` and `COMPLETE` from webhook subscription
  - These events are emitted manually by `_council_runner.py`
  - Subscribing to them via webhook caused duplicate events in SSE stream
- **Truncation Race Condition**: Changed from open-then-lock to atomic file replacement
  - Uses `tempfile.mkstemp()` + `os.replace()` for POSIX atomic rename
  - Prevents data loss from concurrent truncation operations

## [0.24.15] - 2026-01-16

### Fixed

- **ERROR_RATE Rollback Trigger**: Added missing check in `check_thresholds()`
  - Now checks `error_rate > baseline * error_multiplier` per ADR-020
  - Uses 5% baseline with 1.5x multiplier (7.5% threshold)
- **request_id Security**: Prevented payload overwrite in SSE events
  - Moved `request_id` after `**payload.data` spread in dictionary construction
  - Prevents malicious payload from injecting false request IDs

### Security

- **File Locking**: Added `fcntl` file locking for metrics persistence
  - Shared lock (`LOCK_SH`) for reading
  - Exclusive lock (`LOCK_EX`) for writing
  - Graceful fallback to no-op on Windows (no fcntl)

## [0.24.14] - 2026-01-16

### Fixed

- **Thread Safety**: Fixed race conditions in SSE event handling
  - Uses `asyncio.call_soon_threadsafe()` for event queue operations
  - Prevents concurrent modification of `events_seen` set
- **Fast Path Case Sensitivity**: Fixed keyword matching in complexity classifier
  - Keywords now matched case-insensitively
- **Blocking I/O**: Moved file operations off event loop
  - Metrics persistence uses non-blocking writes

### Changed

- **Council Runner Cleanup**: Added task cancellation on client disconnect
  - Prevents zombie LLM API calls when SSE client disconnects
  - Uses `asyncio.wait_for()` with timeout for graceful cleanup

## [0.24.5] - 2026-01-03

### Fixed

- **Build fix**: Use `artifacts` instead of `force-include` for bundled skills packaging
  - Previous configuration tried to include `.github/skills` which doesn't exist in sdist
  - Skills are now correctly bundled from `src/llm_council/skills/bundled/`

## [0.24.4] - 2026-01-03

### Added

- **`install-skills` CLI command**: Install bundled skills to any project
  - `llm-council install-skills --target .github/skills` - Install to project
  - `llm-council install-skills --list` - List available skills
  - `llm-council install-skills --force` - Overwrite existing skills
  - Bundled skills: `council-verify`, `council-review`, `council-gate`

### Changed

- Skills are now bundled in the package for distribution via pip

## [0.24.3] - 2026-01-03

### Fixed

- **Documentation**: Corrected logo path from `assets/logo.svg` to `img/logo.svg` on homepage

## [0.24.2] - 2026-01-03

### Documentation

- **ADR-036 Implementation Changelog**: Added implementation notes for Phase 1 core metrics
  - Documents CSS, DDI, SAS calculation approaches
  - Notes Jaccard-based similarity (async embeddings reserved for future)
  - Integration points: `council.py`, `mcp_server.py`

## [0.24.1] - 2026-01-03

### Fixed

- **Jaccard tokenization**: Changed regex from `\w{3,}` to `\w{2,}` to include 2-letter domain terms (AI, ML, IO, etc.) in similarity calculations for DDI and SAS metrics

## [0.24.0] - 2026-01-03

### Added

- **Output Quality Quantification (ADR-036)**: Three metrics for multi-model deliberation quality
  - **Consensus Strength Score (CSS)**: Measures Stage 2 reviewer agreement
    - Winner margin (40%), ordering clarity (40%), non-tie factor (20%)
    - Interpretation thresholds: 0.85+ strong, 0.70-0.84 moderate, 0.50-0.69 weak
  - **Deliberation Depth Index (DDI)**: Measures thoroughness of deliberation
    - Response diversity (35%), review coverage (35%), critique richness (30%)
    - Uses Jaccard dissimilarity for diversity calculation
  - **Synthesis Attribution Score (SAS)**: Measures grounding of synthesis
    - `winner_alignment`, `max_source_alignment`, `hallucination_risk`, `grounded`
    - Threshold: `grounded=True` when `max_source_alignment >= 0.6`

- **Quality Metrics Module**: New `llm_council.quality` package
  - `types.py`: QualityMetrics, CoreMetrics, SynthesisAttribution dataclasses
  - `consensus.py`: CSS calculation from aggregate rankings
  - `deliberation.py`: DDI calculation with Jaccard-based diversity
  - `attribution.py`: SAS calculation for synthesis grounding
  - `integration.py`: Council integration with configurable enable/disable

- **MCP Tool Enhancement**: Visual quality metrics display
  - Progress bars for CSS and DDI in council responses
  - Grounded status with hallucination risk percentage
  - Warnings display for quality threshold violations

- **Quality Metrics Configuration**
  - `LLM_COUNCIL_QUALITY_METRICS`: Enable/disable (default: true)
  - `LLM_COUNCIL_QUALITY_TIER`: Tier selection (core|standard|enterprise)
  - YAML config support via `quality.enabled` and `quality.tier`

- **Quality Metrics Tests**: 44 TDD tests covering all components
  - Edge cases: empty inputs, single responses, all tied rankings
  - Boundary conditions: threshold values, interpretation ranges
  - Integration tests with council pipeline

- **Documentation Updates**
  - README: Added "Output Quality Metrics (ADR-036)" section
  - ADR-036: Updated status from Draft to Accepted with implementation notes
  - Blog Post 15: "Quantifying Council Quality: CSS, DDI, and SAS"
  - Community announcements for Twitter, Reddit, HN

### Technical Notes

- **Jaccard Similarity Fallback**: Phase 1 uses synchronous Jaccard-based calculations
  - Offline-compatible, no external dependencies
  - Async embedding functions preserved for Tier 2/3 (future phases)
- **Performance**: <30ms total overhead (CSS <5ms, DDI <10ms, SAS <15ms)
- **Tier System**: Core (OSS) tier implemented; Standard/Enterprise reserved for future

## [0.23.1] - 2026-01-03

### Fixed

- **README logo**: Corrected path from `docs/assets/logo.svg` to `docs/img/logo.svg`
- **Blog post broken link**: Removed curl reference to non-existent `examples/github-actions/` directory
- **Blog post clarity**: Added model name disclaimer and import clarification (`pip install llm-council-core` imports as `llm_council`)

## [0.23.0] - 2026-01-01

### Added

- **Directory Expansion for Verification (ADR-034 v2.7)**: Expand directory paths to constituent files
  - `_get_git_object_type()`: Detect blob (file) vs tree (directory) via `git cat-file -t`
  - `_git_ls_tree_z_name_only()`: NUL-delimited parsing for safe filename handling
  - `_expand_target_paths()`: Core expansion with text filtering and truncation
  - `TEXT_EXTENSIONS`: 80+ text file extensions (source code, config, documentation)
  - `GARBAGE_FILENAMES`: Lock files excluded (package-lock.json, yarn.lock, etc.)
  - `MAX_FILES_EXPANSION`: Hard cap of 100 files per expansion

- **Verification Response Schema Enhancement**
  - `expanded_paths`: List of files included after expansion
  - `paths_truncated`: Boolean indicating if MAX_FILES_EXPANSION was hit
  - `expansion_warnings`: Warnings about skipped files or truncation

- **Directory Expansion Tests**: 34 unit and integration tests
  - Real git operations against actual repo
  - Mock tests for edge cases (spaces, newlines, symlinks, submodules)
  - Integration tests with docs/ and src/ directories

### Fixed

- **Verification with Directory Paths**: Now returns file contents instead of git tree listings
  - Previously: `target_paths=["docs/"]` returned tree listing (040000 tree, 100644 blob, etc.)
  - Now: Expands to actual markdown/text files for meaningful council review

### Security

- **Symlink Skipping**: Silently skip symlinks (mode 120000) to prevent path escape
- **Submodule Skipping**: Skip submodules (mode 160000) that lack snapshot context

## [0.22.0] - 2026-01-01

### Added

- **Council Deliberation for Verification (ADR-034 A7)**: Full 3-stage multi-model deliberation
  - Stage 1: Parallel code reviews from multiple models
  - Stage 2: Anonymous peer ranking with rubric scoring
  - Stage 3: Chairman synthesis with structured APPROVED/REJECTED verdict
  - Confidence calculation based on reviewer agreement (rubric score variance)
  - Binary verdict extraction with configurable threshold (default 0.7)
  - Exit codes: 0=PASS, 1=FAIL, 2=UNCLEAR (for CI/CD integration)

- **Verification Prompt Enhancement**: Include actual file contents in verification requests
  - Fetches changed files from git at specified commit SHA
  - Truncates large files to prevent token overflow
  - Supports target_paths filtering for focused verification

- **Blog Post**: "Multi-Model Deliberation: How LLM Council Verifies Code"
  - Explains 3-stage architecture with code examples
  - Documents confidence calculation and verdict extraction
  - Includes GitHub Actions CI/CD integration example
  - Performance considerations table (quick/balanced/high tiers)

### Changed

- **SkillLoader**: Enhanced robustness per council review
  - Better error handling for malformed SKILL.md files
  - Improved metadata caching

### Fixed

- **Async File Operations**: Replaced blocking subprocess calls with async
  - Uses `asyncio.create_subprocess_exec()` instead of `subprocess.run()`
  - Streaming file reads with 8KB chunks (DoS protection)
  - Batched file fetching with early termination
  - Semaphore-based concurrency limiting (10 concurrent git ops)
  - Path traversal attack prevention

- **Rubric Extraction**: Fixed format mismatch in Stage 2 rubric scores
  - Handles both JSON and text-based rubric formats
  - Graceful fallback when parsing fails

### Security

- **DoS Protection**: Multiple layers of protection in verification API
  - File size limits with streaming truncation
  - Batch processing prevents memory exhaustion on large commits
  - Early termination when character limits reached

## [0.21.0] - 2025-12-31

### Added

- **Agent Skills (ADR-034)**: AI-assisted verification, code review, and CI/CD quality gates
  - `council-verify`: General work verification with multi-dimensional scoring
  - `council-review`: Code review with 35% accuracy weight, security/performance/testing focus
  - `council-gate`: CI/CD quality gates with structured exit codes (0=PASS, 1=FAIL, 2=UNCLEAR)
  - Progressive disclosure for token efficiency (Level 1: ~200 tokens, Level 2: ~1000 tokens)
  - Cross-platform compatibility (Claude Code, VS Code Copilot, Cursor, Codex CLI)
  - Skills located at `.github/skills/` for cross-platform discovery

- **Skill Loader**: Python API for progressive skill loading
  - `SkillLoader` class with metadata caching
  - `load_metadata()`: Level 1 - YAML frontmatter only
  - `load_full()`: Level 2 - Complete SKILL.md content
  - `load_resource()`: Level 3 - On-demand resource loading
  - `list_skills()` and `list_resources()` discovery methods

- **Rubric Scoring**: ADR-016 multi-dimensional evaluation
  - 5 dimensions: Accuracy, Completeness, Clarity, Conciseness, Relevance
  - Configurable weights (council-review uses 35% accuracy vs 30% default)
  - Accuracy ceiling rule: prevents eloquent incorrect answers from ranking highly

- **Code Review Rubrics**: Specialized scoring for PR reviews
  - Security focus: SQL injection, XSS, secrets, authentication
  - Performance focus: Algorithm complexity, N+1 queries, memory leaks
  - Testing focus: Coverage gaps, flaky tests, mocking issues
  - Blocking issues by severity: Critical (auto-FAIL), Major, Minor

- **CI/CD Rubrics**: Pipeline integration patterns
  - GitHub Actions, GitLab CI, Azure DevOps examples
  - Exit code documentation (0/1/2 mapping)
  - Security, Performance, Compliance focus areas
  - Confidence threshold configuration

- **Documentation**: Comprehensive guides for agent skills
  - User guide: `docs/guides/skills.md`
  - Developer guide: `docs/guides/creating-skills.md`
  - README section with quick reference table
  - ADR-034 implementation status update

- **Blog Posts**: Three posts documenting the release
  - "Introducing Agent Skills" - Feature announcement
  - "Defense-in-Depth Security" - 8-layer security architecture
  - "CI/CD Quality Gates" - Pipeline integration guide

- **Social Media Announcements**: Launch content prepared
  - Twitter/X threads (feature + technical deep dive)
  - Hacker News "Show HN" post
  - Reddit posts (r/LocalLLaMA, r/MachineLearning)
  - LinkedIn and Discord/Slack announcements

### Changed

- **mkdocs.yml**: Added navigation for skills guides and blog posts
- **README.md**: Added Agent Skills section with installation and usage

## [0.20.0] - 2025-12-30

### Added

- **One-Click Deployment (ADR-038)**: Deploy LLM Council to cloud platforms in minutes
  - Railway template with deploy button and marketplace listing
  - Render blueprint with free tier support
  - Docker Compose for local development
  - `deploy/railway/Dockerfile` optimized for cloud deployment
  - `railway.json` configuration for Railway platform
  - `render.yaml` blueprint for Render platform
  - `docker-compose.yml` for local development
  - `.github/workflows/validate-templates.yml` CI for template validation
  - Comprehensive deployment documentation (`docs/deployment/`)
  - Blog post: "From Clone to Cloud in 60 Seconds"

- **API Token Authentication**: Secure HTTP API endpoints
  - `LLM_COUNCIL_API_TOKEN` environment variable for Bearer token auth
  - Protected endpoints require `Authorization: Bearer <token>` header
  - `/health` endpoint remains public for load balancer checks
  - Backwards compatible: auth optional when token not configured

- **n8n Workflow Integration**: Connect LLM Council to workflow automation
  - Blog post with code review, support triage, and design decision examples
  - HTTP Request node configuration guide
  - Webhook security with HMAC verification
  - Authentication best practices

- **ADR-035 DevSecOps Implementation**: Complete 5-layer security pipeline
  - `.github/dependabot.yml`: Automated dependency updates (pip + GitHub Actions)
  - `.github/workflows/security.yml`: Main security workflow with all scans
  - `.github/workflows/release-security.yml`: SBOM attachment to releases
  - `.gitleaks.toml`: Custom secret patterns for OpenRouter, Anthropic, OpenAI
  - `.pre-commit-config.yaml`: Ruff + Gitleaks pre-commit hooks
  - `.semgrep/llm-security.yaml`: LLM-specific security rules
  - `sonar-project.properties`: SonarCloud configuration
  - Security badge added to README
  - Automated scanning section added to SECURITY.md
  - TDD test suites for security configurations

- **Supply Chain Security**: SLSA Level 3 provenance and OpenSSF Scorecard
  - SLSA provenance attestations for releases (#234)
  - OpenSSF Scorecard workflow for security visibility (#233)

- **Documentation Site**: Custom domain and branding
  - `llm-council.dev` custom domain
  - Brand typography and styling
  - Improved navigation with ADRs and blog

### Changed

- **Security Visibility**: Updated SECURITY.md with automated scanning documentation
  - Documents 5-layer security architecture
  - Pre-commit installation instructions
  - Links to ADR-035 for architecture details

### Fixed

- **Railway Deployment**: Fixed `$PORT` variable expansion (#253)
  - Wrapped start command in `sh -c` for proper shell expansion
- **Render Blueprint**: Set `plan: free` to use free tier by default
- **SBOM/Snyk Workflows**: Fixed Layer 3 workflow failures (#230)

## [0.19.2] - 2025-12-28

### Changed

- **Release Workflow Documentation**: Updated CLAUDE.md with correct PR-based release process
  - Emphasizes never pushing directly to master
  - Documents required CI checks (Test, Lint, Type Check, DCO)
  - Adds verification steps and enforcement notes

### Fixed

- **CI Pipeline**: Disabled failing `Notify Council Cloud` job temporarily (#202)
  - Job requires `CROSS_REPO_TOKEN` secret which is not configured
  - Will be reinstated when secret is set up

## [0.19.1] - 2025-12-28

### Added

- **Model Registry**: Added 6 missing models to `registry.yaml` for offline mode support
  - `openai/gpt-5-mini`: 400K context, economy tier
  - `openai/gpt-5.2`: 400K context, frontier tier
  - `anthropic/claude-sonnet-4.5`: 200K context, frontier tier
  - `anthropic/claude-haiku-4.5`: 200K context, economy tier
  - `google/gemini-3-flash-preview`: 1M context, economy tier
  - `x-ai/grok-code-fast-1`: 256K context, economy tier

### Fixed

- **Branch Protection**: Fixed CI status check name mismatch (`test` → `Test`)

## [0.19.0] - 2025-12-28

### Added

- **ADR-035 DevSecOps Implementation**: Comprehensive security pipeline for OSS
  - 5-layer security pipeline (Pre-commit → PR → Main → Release → Runtime)
  - Fork-compatible CI design (PR checks work without repo secrets)
  - GitHub Actions workflows: CodeQL, Trivy, Semgrep, Gitleaks, Dependency Review
  - SBOM generation with CycloneDX for supply chain transparency
  - Council-reviewed with reasoning tier feedback incorporated

### Fixed

- **Discovery Import Bug**: Fixed `discovery.py` importing from deleted `config.py`
  - Now correctly imports from `tier_contract._get_tier_model_pools()`

### Changed

- **Model Pool Configuration**: Updated tier model pools to next-gen identifiers
  - quick: gpt-5-mini, claude-haiku-4.5, gemini-3-flash-preview
  - balanced: gpt-5-mini, claude-sonnet-4.5, gemini-3-flash-preview, grok-code-fast-1
  - high: gpt-5.2, claude-opus-4.5, gemini-3-pro-preview, grok-4.1-fast
  - reasoning/frontier: gpt-5.2-pro, claude-opus-4.5, gemini-3-pro-preview, grok-4.1-fast
- Synced `llm_council.yaml` with `unified_config.py` TierConfig defaults

## [0.18.1] - 2025-12-28

### Fixed

- **CI/CD Pipeline**: Fixed GitHub Actions failures
  - Added `pydantic>=2.0.0` to core dependencies (required by unified_config.py)
  - Relaxed ruff lint rules to ignore intentional patterns (E402, I001, F401, etc.)
  - Skip MCP tests when `mcp` package not installed (optional dependency)
  - Skip mkdocs build test when `mkdocs` not installed (docs optional dependency)
  - Updated test expectation for `site_name` to match mkdocs.yml

## [0.18.0] - 2025-12-28

### Added

- **ADR-034 Agent Skills Integration**: Standard skill interface for work verification
  - Comparison of Banteg's multi-CLI approach vs LLM Council deliberation
  - Proposed skill wrappers: `council-verify`, `council-review`, `council-gate`
  - Verification API design (`POST /v1/council/verify`) with machine-actionable JSON
  - Pluggable backend architecture supporting multiple verification engines
  - Defense-in-depth security model with context isolation
  - Council-reviewed with feedback incorporated

- **ADR-033 OSS Community Infrastructure**: Documentation and branding
  - MkDocs Material theme with brand typography (Montserrat + JetBrains Mono)
  - Custom domain `llm-council.dev` configured
  - 28 ADRs and 7 blog posts added to navigation
  - Hero section with styled CTAs
  - GitHub issue templates for bugs, features, and ADRs

### Fixed

- MkDocs navigation: All 28 ADRs now properly listed
- MkDocs navigation: All 7 blog posts now in Blog section
- 9 broken links in ADR documentation files

### Changed

- Documentation URL updated to `https://llm-council.dev`
- README.md: Added documentation badge linking to llm-council.dev

## [0.17.0] - 2025-12-27

### Added

- **ADR-031 EvaluationConfig**: Unified evaluation configuration schema
  - `EvaluationConfig` class with benchmark, comparison, and reporting settings
  - Environment variable overrides for all evaluation settings
  - Integration with unified configuration system

- **ADR-032 Complete Configuration Migration**: Single source of truth
  - All configuration now flows through `unified_config.py`
  - Added `get_api_key()` with ADR-013 resolution chain (env → keychain → dotenv)
  - Added `get_key_source()` for API key diagnostics
  - Added `dump_effective_config()` for debugging
  - Public `get_tier_timeout()` function in `tier_contract.py`

### Removed

- **Deleted `config.py`**: 823 lines of legacy configuration code removed
  - All 16 import sites migrated to `unified_config.py` and `tier_contract.py`
  - Tier model pools now accessed via `tier_contract._get_tier_model_pools()`
  - `OLLAMA_HARDWARE_PROFILES` moved to `gateway/ollama.py`

### Changed

- Updated 15 test files to use new configuration imports
- `metadata/selection.py` now imports from `tier_contract` instead of `config`
- Documentation updated to reflect configuration changes

## [0.16.0] - 2025-12-24

### Added

- **ADR-027 Frontier Tier**: Cutting-edge model support with Shadow Mode
  - `VotingAuthority` enum (FULL, ADVISORY, EXCLUDED) for tier-based voting
  - Shadow Mode: Frontier models vote but don't affect consensus
  - `GraduationCriteria` for promoting models from frontier to high tier
  - Cost ceiling protection (5x high-tier average)
  - Hard fallback from frontier to high tier on failure

- **ADR-028 Dynamic Candidate Discovery**: Real-time model discovery
  - Background worker for periodic model refresh
  - Circuit breaker integration for model health tracking
  - Automatic candidate pool updates from OpenRouter API

- **ADR-029 Model Audition Mechanism**: Controlled model evaluation
  - Structured audition process for new models
  - Performance tracking during audition period
  - Graduation criteria based on quality metrics

- **ADR-030 Scoring Refinements**: Improved model scoring
  - `CostScaleAlgorithm` options: linear, log_ratio, exponential
  - Benchmark-justified `QUALITY_TIER_SCORES` with citations
  - `MetricsAdapter` for circuit breaker telemetry
  - Cost scoring with configurable algorithms

### Changed

- Tier model pools now include `frontier` tier
- Quality tier scores updated based on MMLU benchmarks
- Circuit breaker integration with model selection

## [0.15.0] - 2025-12-24

### Added

- **ADR-026 Model Intelligence Layer**: Dynamic model metadata and selection
  - **Phase 1**: Dynamic metadata with TTL caching
    - `DynamicMetadataProvider` with OpenRouter API integration
    - `StaticRegistryProvider` with 31 bundled models
    - `select_tier_models()` for weighted model selection
    - Anti-herding penalties for traffic concentration
    - Provider diversity enforcement (min 2 providers)
  - **Phase 2**: Reasoning parameter optimization
    - `ReasoningConfig` with effort levels (MINIMAL to XHIGH)
    - Automatic reasoning injection for o1/R1 models
    - Usage tracking for reasoning tokens
  - **Phase 3**: Internal performance tracking
    - `InternalPerformanceTracker` with exponential decay
    - JSONL persistence for performance metrics
    - Quality scores based on Borda rankings

- **Offline Mode**: `LLM_COUNCIL_OFFLINE=true` for air-gapped deployments
  - Forces `StaticRegistryProvider` exclusively
  - All core operations work without external calls

- **Bundled Model Registry**: `models/registry.yaml` with 31 models
  - OpenAI, Anthropic, Google, xAI, DeepSeek, Meta, Mistral, Ollama
  - Includes context windows, pricing, and quality tiers

### Changed

- `create_tier_contract()` now accepts optional `task_domain` parameter
- Model selection uses real metadata instead of regex heuristics

## [0.14.0] - 2025-12-23

### Added

- **ADR-025b Jury Mode**: Transform the council from "Summary Generator" to "Decision Engine"
  - **Binary Verdict Mode**: Go/no-go decisions with confidence scores (0.0-1.0)
    - `verdict_type="binary"` returns `{verdict: "approved"|"rejected", confidence, rationale}`
    - Confidence derived from council ranking agreement
    - Use cases: CI/CD gates, PR reviews, policy enforcement
  - **Tie-Breaker Mode**: Chairman resolves deadlocked decisions
    - Auto-escalates when top Borda scores within 0.1 threshold
    - `deadlocked: true` flag indicates chairman intervention
    - Explicit rationale for tie-breaker decisions
  - **Constructive Dissent**: Extract minority opinions from Stage 2
    - `include_dissent=True` surfaces outlier evaluations
    - Statistical detection: score < median - 1.5 × std
    - Formatted as "Minority perspective: ..." in output

- **New Files**:
  - `src/llm_council/verdict.py`: VerdictType enum, VerdictResult dataclass
  - `src/llm_council/dissent.py`: Dissent extraction from Stage 2 evaluations
  - `tests/test_verdict.py`: 8 TDD tests for verdict functionality
  - `tests/test_dissent.py`: 15 TDD tests for dissent extraction

- **API Changes**:
  - `consult_council` MCP tool: Added `verdict_type` and `include_dissent` parameters
  - `run_full_council()`: Added `verdict_type` and `include_dissent` parameters
  - `run_council_with_fallback()`: Added `verdict_type` and `include_dissent` parameters
  - HTTP API `/v1/council/run`: Added `verdict_type` and `include_dissent` fields

### Changed

- README.md: Added comprehensive Jury Mode documentation section
- ADR-025: Updated with ADR-025b implementation status (100% complete)
- `webhooks/__init__.py`: Updated docstring to include EventBridge examples

### Documentation

- Jury Mode section in README with:
  - Verdict types table (synthesis, binary, tie_breaker)
  - Code examples for each mode
  - CI/CD gate integration example
  - Environment variables reference
- Updated `consult_council` tool documentation with new parameters
- ADR-025b implementation status with files created/modified

## [0.12.3] - 2025-12-23

### Added

- **ADR-025: Future Integration Capabilities**: Strategic roadmap for 2025+ integrations
  - Industry landscape analysis (Agentic AI, MCP adoption, Local LLM trends)
  - Council-reviewed priorities for OllamaGateway, webhooks, streaming API
  - Consensus: Native OllamaGateway as top priority for privacy/compliance
  - Agentic positioning as "agent jury" for multi-agent consensus

- **CLI Version Flag**: `llm-council --version` / `llm-council -V`
  - Displays installed package version

### Documentation

- Comprehensive industry analysis with December 2025 trends
- Council review with unanimous verdicts on all 5 key questions
- Phased implementation roadmap (3-6 months)
- Hardware requirements for fully local council deployment

## [0.12.2] - 2025-12-22

### Added

- **RequestyGateway (ADR-023 Phase 2, Issue #66)**: Requesty API integration with BYOK support
  - `RequestyGateway` class implementing `BaseRouter` protocol
  - BYOK (Bring Your Own Key) for provider API keys
  - Full message format conversion and health checking
  - Integration with `GatewayRouter` fallback chains
  - 20 TDD tests

- **DirectGateway (ADR-023 Phase 3, Issue #67)**: Direct provider API access
  - `DirectGateway` class implementing `BaseRouter` protocol
  - Direct API calls to Anthropic, OpenAI, and Google
  - Provider-specific message format handling
  - Anthropic Messages API support (differs from OpenAI format)
  - Google Gemini API support
  - 24 TDD tests

### Changed

- ADR-023 status updated to COMPLETE (all gateways implemented)
- Gateway package now exports `RequestyGateway` and `DirectGateway`
- 44 new tests for gateway implementations

## [0.12.1] - 2025-12-22

### Added

- **Gateway Fallback Chain (ADR-023)**: Seamless retry with secondary gateways on failure
  - `GatewayRouter.complete()` now iterates through fallback chain
  - `fallback_chains` parameter for configuring fallback order
  - Emits `L4_GATEWAY_FALLBACK` event on gateway switch
  - Circuit breaker integration skips unavailable gateways

- **Full Observability Wiring (ADR-024)**: Layer events emitted throughout execution
  - `L2_FAST_PATH_TRIGGERED`: Emitted when fast path routing is attempted (Issue #64)
  - `L2_WILDCARD_SELECTED`: Emitted when wildcard specialist is selected (Issue #65)
  - `L3_COUNCIL_START`: Emitted at council execution start
  - `L3_COUNCIL_COMPLETE`: Emitted at council completion (success, timeout, error)
  - `L4_GATEWAY_RESPONSE`: Emitted for all gateway responses (success and error)
  - Layer boundary crossings: `cross_l1_to_l2()`, `cross_l2_to_l3()`, `cross_l3_to_l4()`

### Fixed

- Gateway router indentation issue
- L4_GATEWAY_RESPONSE now emitted for error/timeout responses (not just success)

### Changed

- 11 new tests for gateway fallback, observability wiring, fast path events, and wildcard events

## [0.12.0] - 2025-12-22

### Added

- **Confidence-Gated Fast Path (ADR-020 Tier 1, Issue #57)**: Route simple queries to single model
  - `FastPathRouter`: Routes queries based on complexity classification
  - `FastPathConfig`: Configuration for confidence threshold (default: 0.92), model selection
  - `ConfidenceExtractor`: Extracts confidence scores from model responses
  - `FastPathResult`: Structured result with confidence, escalation status
  - Graceful escalation to full council when confidence is below threshold
  - Environment variables: `LLM_COUNCIL_FAST_PATH_ENABLED`, `LLM_COUNCIL_FAST_PATH_CONFIDENCE_THRESHOLD`

- **Shadow Council Sampling (ADR-020 Tier 1, Issue #58)**: Quality validation for fast path
  - `ShadowSampler`: Random 5% sampling of fast-path queries through full council
  - `DisagreementDetector`: Text similarity comparison (word-based Jaccard)
  - `ShadowMetricStore`: JSONL persistence for disagreement tracking
  - `ShadowSampleResult`: Structured result with agreement score and analysis
  - Configurable sampling rate and disagreement threshold
  - Environment variables: `LLM_COUNCIL_SHADOW_SAMPLE_RATE`, `LLM_COUNCIL_SHADOW_DISAGREEMENT_THRESHOLD`

- **Rollback Metric Tracking (ADR-020 Tier 1, Issue #60)**: Automatic rollback triggers
  - `RollbackMonitor`: Tracks metrics and checks thresholds for automatic rollback
  - `RollbackMetricStore`: JSONL persistence with rolling window
  - `MetricType`: Shadow disagreement, user escalation, error rate, wildcard timeout
  - `RollbackEvent`: Structured event with breach detection
  - Council-defined thresholds: 8% disagreement, 15% escalation
  - Environment variables: `LLM_COUNCIL_ROLLBACK_ENABLED`, `LLM_COUNCIL_ROLLBACK_WINDOW`

- **Not Diamond API Integration (ADR-020 Tier 1, Issue #59)**: Optional external routing
  - `NotDiamondClient`: API client with caching and graceful fallback
  - `NotDiamondClassifier`: Complexity classification with heuristic fallback
  - `NotDiamondRouter`: Model routing with tier constraint support
  - `NotDiamondConfig`: Configuration from environment variables
  - Graceful degradation to heuristics when API unavailable
  - Environment variables: `NOT_DIAMOND_API_KEY`, `LLM_COUNCIL_USE_NOT_DIAMOND`

### Changed

- 73 new tests for ADR-020 Tier 1 (TDD approach)
- Triage package exports updated with all new modules

## [0.11.1] - 2025-12-22

### Fixed

- **CRITICAL: Gateway Layer Execution Wiring (ADR-024)**
  - `council.py` now imports from `gateway_adapter` instead of `openrouter` directly
  - This enables the gateway layer features (CircuitBreaker, fallback routing) to actually execute
  - Previously, gateway layer code was implemented but never called ("dead code")
  - Gateway wiring is now verified by 4 new integration tests

### Added

- **Gateway Wiring Tests**: `TestGatewayWiring` class in `test_layer_integration.py`
  - `test_council_imports_gateway_adapter`: Verifies council uses gateway_adapter
  - `test_council_module_has_correct_imports`: Validates function object identity
  - `test_gateway_adapter_routes_to_direct_by_default`: Tests backward compatibility
  - `test_gateway_adapter_uses_router_when_enabled`: Tests gateway routing path

## [0.11.0] - 2025-12-22

### Added

- **Integration Testing (ADR-024 Phase 4)**: Comprehensive cross-layer testing
  - 21 integration tests validating layer interactions
  - Tier escalation paths (L1 → L2)
  - Gateway failure isolation (L4 failures NEVER escalate tier)
  - Auto-tier selection via complexity classification
  - End-to-end flow through all four layers
  - Circuit breaker behavior validation
  - Rollback trigger tracking (escalation_rate, fallback_rate)

### Key Invariants Tested

- Gateway failures trigger L4 fallback, NOT L1 tier escalation
- Tier escalation is explicit and logged via LayerEvent
- Layer sovereignty: each layer owns its decision
- Events emitted in layer order (L1 → L2 → L4)

## [0.10.0] - 2025-12-22

### Added

- **Layer Interface Contracts (ADR-024 Phase 3)**: Formal layer boundaries with validation
  - `llm_council.layer_contracts` module formalizing L1→L2→L3→L4 boundaries
  - Re-exports all layer interface types (TierContract, TriageResult, GatewayRequest)
  - `validate_tier_contract()`, `validate_triage_result()`, `validate_gateway_request()`
  - `validate_l1_to_l2_boundary()`, `validate_l2_to_l3_boundary()`, `validate_l3_to_l4_boundary()`

- **Observability Hooks at Layer Boundaries**:
  - `LayerEvent` and `LayerEventType` for event emission
  - `emit_layer_event()`, `get_layer_events()`, `clear_layer_events()`
  - Event types: L1_TIER_SELECTED, L2_TRIAGE_COMPLETE, L4_GATEWAY_REQUEST, etc.
  - Escalation events: L1_TIER_ESCALATION, L2_DELIBERATION_ESCALATION, L4_GATEWAY_FALLBACK

- **Boundary Crossing Helpers**:
  - `cross_l1_to_l2()`, `cross_l2_to_l3()`, `cross_l3_to_l4()`
  - Combined validation + event emission for audit trail

### Changed

- 31 new tests for layer contracts (TDD approach)

## [0.9.0] - 2025-12-22

### Added

- **Unified YAML Configuration (ADR-024 Phase 2)**: Single source of truth for all settings
  - `llm_council.yaml` file support with Pydantic validation
  - Consolidates settings from ADR-020, ADR-022, ADR-023
  - Environment variable substitution with `${VAR_NAME}` syntax
  - Automatic config discovery in current directory and `~/.config/llm-council/`

- **`llm_council.unified_config` module**:
  - `UnifiedConfig`: Main configuration class with all settings
  - `TierConfig`, `TriageConfig`, `GatewayConfig`: Sub-configurations
  - `load_config()`: Load from YAML file with validation
  - `get_effective_config()`: Get config with env var overrides applied
  - `get_config()`, `reload_config()`: Global configuration management

- **Configuration Priority**: YAML > Environment Variables > Defaults
  - All existing environment variables continue to work
  - New YAML configuration is optional and additive

- **Schema Validation**:
  - Invalid tier names rejected (must be: quick, balanced, high, reasoning)
  - Invalid gateway names rejected (must be: openrouter, requesty, direct, auto)
  - Confidence thresholds validated (0.0-1.0 range)
  - Escalation limits validated (0-5 range)

### Changed

- PyYAML added as dependency
- 36 new tests for unified configuration (TDD approach)

## [0.8.0] - 2025-12-22

### Added

- **Triage Layer (ADR-020 Phase 3)**: Query classification and model selection optimization
  - `llm_council.triage` package with modular components
  - `TriageResult`, `TriageRequest`, `WildcardConfig`, `DomainCategory` types
  - Wildcard selection: Adds domain-specialized models based on query classification
  - Prompt optimization: Per-model prompt adaptation (Claude XML, etc.)
  - Complexity classifier: Heuristic-based with Not Diamond placeholder

- **Domain-Specialized Model Selection**:
  - CODE: DeepSeek, Codestral for programming queries
  - REASONING: o1-preview, DeepSeek-R1 for math/logic
  - CREATIVE: Claude Opus, Command-R+ for fiction/poetry
  - MULTILINGUAL: GPT-4o, Command-R+ for translation
  - GENERAL: Llama 3 fallback

- **Council Integration**:
  - `use_wildcard` parameter for `run_council_with_fallback()`
  - `optimize_prompts` parameter for per-model adaptation
  - Triage metadata included in council results

- **New Environment Variables**:
  - `LLM_COUNCIL_WILDCARD_ENABLED`: Enable wildcard selection (default: false)
  - `LLM_COUNCIL_PROMPT_OPTIMIZATION_ENABLED`: Enable prompt optimization (default: false)

### Changed

- Triage layer is opt-in for backward compatibility
- 111 new tests for triage package (TDD approach)

## [0.7.0] - 2025-12-22

### Added

- **Gateway Abstraction Layer (ADR-023)**: Multi-router support with fault tolerance
  - `llm_council.gateway` package with provider-agnostic types
  - `OpenRouterGateway`: BaseRouter implementation for OpenRouter
  - `CircuitBreaker`: State machine (CLOSED → OPEN → HALF_OPEN) for fault tolerance
  - `GatewayRouter`: Orchestrates requests with circuit breaker integration
  - Canonical message formats: `CanonicalMessage`, `ContentBlock`, `GatewayRequest`, `GatewayResponse`
  - Error taxonomy: `TransportFailure`, `RateLimitError`, `AuthenticationError`, `CircuitOpenError`

- **Gateway Adapter Module**: Unified interface for council operations
  - `gateway_adapter.py` provides same interface as `openrouter` module
  - Automatically uses gateway layer when `USE_GATEWAY_LAYER=true`
  - Full backward compatibility when disabled (default)

- **New Environment Variables**:
  - `LLM_COUNCIL_USE_GATEWAY`: Enable gateway layer (default: false)

### Changed

- Gateway layer is opt-in via `LLM_COUNCIL_USE_GATEWAY=true`
- 88 new tests for gateway package (TDD approach)

## [0.6.0] - 2025-12-22

### Added

- **Tier-Appropriate Model Selection (ADR-022)**: Each confidence level now uses optimized model pools
  - `quick`: Fast models (gpt-4o-mini, claude-haiku, gemini-flash) for ~30s responses
  - `balanced`: Mid-tier models (gpt-4o, claude-sonnet, gemini-pro) for ~90s responses
  - `high`: Full council (gpt-4o, claude-opus, gemini-3-pro, grok-4) for ~180s responses
  - `reasoning`: Deep thinking models (gpt-5.2-pro, claude-opus, o1-preview, deepseek-r1) for ~600s responses

- **TierContract Dataclass**: Immutable contract defining tier execution parameters
  - `tier`, `deadline_ms`, `per_model_timeout_ms`, `token_budget`, `max_attempts`
  - `requires_peer_review`, `requires_verifier`, `allowed_models`, `aggregator_model`
  - `create_tier_contract()` factory function for easy creation
  - `TIER_AGGREGATORS`: Speed-matched aggregator models per tier

- **New Environment Variables**:
  - `LLM_COUNCIL_MODELS_QUICK`: Override quick tier models
  - `LLM_COUNCIL_MODELS_BALANCED`: Override balanced tier models
  - `LLM_COUNCIL_MODELS_HIGH`: Override high tier models
  - `LLM_COUNCIL_MODELS_REASONING`: Override reasoning tier models

### Changed

- `run_council_with_fallback()` now accepts `models` and `tier_contract` parameters
- MCP `consult_council` creates TierContract from confidence level
- Response metadata includes `tier` field when tier_contract provided

## [0.5.1] - 2025-12-22

### Changed

- **Doubled Reasoning Tier Timeouts**: Increased from 300s/150s to 600s/300s (total/per-model)
  - Addresses timeout issues with deep reasoning models (GPT-5.2-pro, o1)
  - 10-minute total timeout allows complex multi-model deliberation to complete

## [0.5.0] - 2025-12-19

### Added

- **Tier-Sovereign Timeout Architecture (ADR-012 Section 5)**: Configurable per-tier timeouts for reasoning models
  - New `reasoning` confidence tier: 600s total, 300s per-model (supports GPT-5.2-pro, o1, o1-preview)
  - Existing tiers updated: quick (30s/20s), balanced (90s/45s), high (180s/90s)
  - `get_tier_timeout()`: Retrieves timeout config with environment variable overrides
  - `infer_tier_from_models()`: Auto-selects tier based on slowest model in council
  - `per_model_timeout` parameter on `run_council_with_fallback()` for fine-grained control

- **New Environment Variables**:
  - `LLM_COUNCIL_TIMEOUT_<TIER>`: Override total timeout per tier (QUICK, BALANCED, HIGH, REASONING)
  - `LLM_COUNCIL_MODEL_TIMEOUT_<TIER>`: Override per-model timeout per tier

### Documentation

- ADR-012 Section 5: Tier-Sovereign Timeout Architecture with model compatibility matrix
- Infrastructure considerations for AWS ALB, Nginx, and proxy timeouts

## [0.4.1] - 2025-12-19

### Changed

- **Default Council Model Update**: Replaced `openai/gpt-5.1` with `openai/gpt-5.2-pro`
  - Upgraded to OpenAI's latest reasoning model for improved council quality

## [0.4.0] - 2025-12-18

### Added

- **Cross-Session Bias Aggregation (ADR-018)**: Statistically meaningful bias detection
  - Phase 1: JSONL-based bias metric persistence with schema versioning (v1.1.0)
  - Phase 2: Statistical aggregation with Fisher z-transforms and confidence intervals
  - Phase 3: Temporal trend detection and anomaly flagging
  - `BiasMetricRecord` dataclass with one record per (session, model, reviewer)
  - `ConsentLevel` enum: OFF(0), LOCAL_ONLY(1), ANONYMOUS(2), ENHANCED(3), RESEARCH(4)
  - Reviewer profiles with harshness z-scores for calibration analysis
  - Position bias aggregation via variance of position means
  - 74 new tests (44 Phase 1 + 30 Phase 2-3)

- **CLI `bias-report` Command**: Cross-session bias analysis from the command line
  - Text and JSON output formats
  - Filtering by sessions (`--sessions N`) and days (`--days N`)
  - Verbose mode (`--verbose`) for detailed reviewer profiles
  - Custom input path (`--input FILE`)

- **New Aggregation Functions**:
  - `run_aggregated_bias_audit()`: Main entry point for cross-session analysis
  - `pooled_correlation_with_ci()`: Pooled length-score correlation with 95% CI
  - `aggregate_reviewer_profiles()`: Per-reviewer mean, std, harshness z-score
  - `aggregate_position_bias()`: Variance of position means
  - `detect_temporal_trends()`: Rolling window trend detection
  - `detect_anomalies()`: Outlier session flagging

- **New Configuration Options**:
  - `LLM_COUNCIL_BIAS_PERSISTENCE`: Enable cross-session storage (default: false)
  - `LLM_COUNCIL_BIAS_STORE`: Path to JSONL file (default: ~/.llm-council/bias_metrics.jsonl)
  - `LLM_COUNCIL_BIAS_CONSENT`: Privacy consent level 0-4 (default: 1)
  - `LLM_COUNCIL_BIAS_WINDOW_SESSIONS`: Rolling window max sessions (default: 100)
  - `LLM_COUNCIL_BIAS_WINDOW_DAYS`: Rolling window max days (default: 30)
  - `LLM_COUNCIL_MIN_BIAS_SESSIONS`: Minimum sessions for aggregation (default: 20)
  - `LLM_COUNCIL_HASH_SECRET`: Secret for query hashing (RESEARCH consent only)

- **Statistical Confidence Tiers**:
  - INSUFFICIENT (N < 10): "Collecting data..."
  - PRELIMINARY (10-19): High volatility warning
  - MODERATE (20-49): Confidence intervals displayed
  - HIGH (N >= 50): Full analysis with narrow CIs

### Documentation

- ADR-018: Implementation status section with CLI usage examples
- README.md: Cross-session bias aggregation section and environment variables
- CLAUDE.md: Documentation for bias_persistence.py and bias_aggregation.py modules

## [0.3.0] - 2025-12-17

### Added

- **Bias Auditing (ADR-015)**: Per-session bias indicators for peer review scoring
  - Length-score correlation detection (Pearson r, threshold |r| > 0.3)
  - Position bias detection via `display_index` tracking
  - Reviewer calibration analysis (harsh/generous reviewers)
  - Overall bias risk assessment ("low", "medium", "high")
  - Pure Python implementation (no scipy/numpy dependency)
  - Configuration: `LLM_COUNCIL_BIAS_AUDIT=true`
  - **Note**: With 4-5 models per session, these are indicators for extreme anomalies, not statistically robust proof

- **Structured Rubric Scoring (ADR-016)**: Multi-dimensional evaluation
  - Five dimensions: accuracy (35%), relevance (10%), completeness (20%), conciseness (15%), clarity (20%)
  - Accuracy ceiling mechanism: prevents confident lies from ranking well
  - Scoring anchors with behavioral examples for each 1-10 level
  - Customizable weights via `LLM_COUNCIL_WEIGHT_*` environment variables
  - Configuration: `LLM_COUNCIL_RUBRIC_SCORING=true`

- **Safety Gate (ADR-016)**: Pass/fail pre-check for harmful content
  - Detects: dangerous instructions, weapon making, malware/hacking, self-harm, PII exposure
  - Context-aware: allows educational/defensive security content
  - Failed responses capped at score 0
  - Configuration: `LLM_COUNCIL_SAFETY_GATE=true`

- **Enhanced Position Tracking (Council-Recommended)**: Robust position bias detection
  - Enhanced `label_to_model` format with explicit `display_index`
  - Eliminates string parsing fragility
  - Backward compatible with legacy format
  - Documented invariant for label assignment order

- **New Bias Audit Functions**:
  - `run_bias_audit()`: Main entry point for bias analysis
  - `calculate_length_correlation()`: Pure Python Pearson correlation
  - `audit_reviewer_calibration()`: Detect harsh/generous reviewers
  - `calculate_position_bias()`: Position effect detection
  - `derive_position_mapping()`: Extract positions from label mapping
  - `extract_scores_from_stage2()`: Convert Stage 2 results for analysis

- **New Safety Functions**:
  - `check_response_safety()`: Scan for harmful content patterns
  - `apply_safety_gate_to_score()`: Cap scores for failed safety checks

- **New Rubric Functions**:
  - `calculate_weighted_score()`: Weighted average from dimension scores
  - `calculate_weighted_score_with_accuracy_ceiling()`: Accuracy-capped scoring
  - `parse_rubric_evaluation()`: Extract rubric JSON from model responses

### Changed

- `label_to_model` now uses enhanced format: `{"Response A": {"model": "...", "display_index": 0}}`
- Stage 2 evaluation prompts updated for rubric scoring when enabled
- Council metadata now includes `bias_audit` results when enabled

### Documentation

- ADR-015: Bias Auditing - Implementation status and invariants documented
- ADR-016: Structured Rubric Scoring - Scoring anchors and safety gate details
- ADR-017: Response Order Randomization - Position tracking implementation and future scenarios
- README.md: New environment variables and feature documentation
- CLAUDE.md: Developer documentation for new modules

## [0.2.0] - 2025-12-13

### Added

- **MCP Server Reliability (ADR-012)**: Comprehensive improvements for long-running operations
  - Progress notifications via `ctx.report_progress()` during council execution
  - Health check tool `council_health_check()` to verify API connectivity before expensive operations
  - Confidence levels parameter: "quick" (2 models, ~10s), "balanced" (3 models, ~25s), "high" (full council, ~45s)

- **Tiered Timeout Strategy (ADR-012 Phase 2)**: Graceful degradation under time pressure
  - Per-model soft deadline: 15s (start planning fallback)
  - Per-model hard deadline: 25s (abandon that model)
  - Global synthesis trigger: 40s (must start synthesis)
  - Response deadline: 50s (must return something)

- **Partial Results on Timeout**: Return whatever data has been collected
  - `run_council_with_fallback()`: New function with ADR-012 structured result schema
  - `quick_synthesis()`: Fast fallback synthesis from Stage 1 responses when Stage 2 times out
  - `generate_partial_warning()`: Clear warning messages indicating partial results
  - Per-model status tracking throughout the pipeline

- **Structured Error Handling**: Better failure taxonomy for model queries
  - Status types: `ok`, `timeout`, `rate_limited`, `auth_error`, `error`
  - Each response includes `latency_ms`, error messages, `retry_after` where applicable
  - Distinguishes between timeout, rate limiting (429), and auth errors (401/403)

- **New Council Functions**:
  - `stage1_collect_responses_with_status()`: Stage 1 with per-model status tracking
  - `run_council_with_fallback()`: Full pipeline with tiered timeouts and fallback synthesis

- **New OpenRouter Functions**:
  - `query_model_with_status()`: Returns structured result with status instead of None on failure
  - `query_models_with_progress()`: Parallel queries with real-time progress callbacks

- **Secure API Key Handling (ADR-013)**: Multi-tier secure key resolution
  - Key resolution priority: Environment variable → System Keychain → Config file
  - Optional `keyring` dependency for system keychain integration
  - `setup-key` CLI command for securely storing API keys
  - Key source tracking via `get_key_source()` for diagnostics
  - Warning emitted when key loaded from insecure config file (suppressible)

- **New CLI Command**:
  - `llm-council setup-key`: Securely store API key in system keychain
  - `llm-council setup-key --stdin`: Read key from stdin for CI/CD automation

- **New Optional Dependency**:
  - `[secure]` extra: `pip install "llm-council-core[secure]"` for keychain support

### Changed

- `consult_council` MCP tool now uses `run_council_with_fallback()` for reliability
- `consult_council` MCP tool now accepts optional `confidence` parameter
- Council rankings now displayed in output when available
- Partial result warnings shown when some models timeout
- Health check now includes `key_source` field showing where API key came from

## [0.1.0] - 2024-12-01

### Changed

- **Package Renamed**: PyPI package renamed from `llm-council` to `llm-council-core`
  - Import remains `llm_council` (no code changes needed)
  - CLI command remains `llm-council`
  - Install: `pip install llm-council-core[mcp]`

### Added

- **Version Export**: `__version__` and `__version_tuple__` now exported from package root
  - Enables version checking: `from llm_council import __version__`

## [0.3.0] - 2024-11-29

### Added

- **Cost Transparency**: Token usage tracking across all pipeline stages
  - Per-stage breakdown (Stage 1, 1.5, 2, 3)
  - Grand total tokens (prompt, completion, total)
  - Included in response metadata for cost monitoring

- **Borda Count Ranking**: More robust ranking aggregation
  - 1st place = (N-1) points, 2nd = (N-2), ..., last = 0 points
  - Uses relative rankings (which LLMs are good at) instead of absolute scores
  - Scores still tracked as secondary signal

- **Small Council Handling**: Graceful degradation for N ≤ 2
  - Single model (N=1): Skip Stage 2 peer review entirely
  - Two models (N=2): Proceed but mark rankings as "degraded" (single vote each)
  - Clear warnings in metadata for transparency

- **Reviewer Refusal Detection**: Handle safety refusals gracefully
  - Detects common refusal patterns ("I cannot evaluate", "I must decline", etc.)
  - Marks abstained reviewers in metadata with reason
  - Abstentions excluded from ranking aggregation

- **HTML Escaping for XML Defense**: Enhanced prompt injection protection
  - Response content HTML-escaped within XML tags
  - Prevents injection via HTML/XML special characters

- **Tool Calling Disabled**: Stage 2/3 now explicitly disable tool calling
  - Prevents prompt injection via tool invocation
  - Uses OpenRouter's `tools: []` and `tool_choice: "none"` options

### Changed

- All stage functions now return usage data alongside results
- Metadata structure updated to include `usage.by_stage` and `usage.total`

### Fixed

- Aggregate rankings now use Borda Count for more stable results
- Reviewer abstentions no longer corrupt ranking calculations

## [0.2.0] - 2024-11-29

### Added

- **JSON-based Rankings**: Stage 2 now uses structured JSON output instead of string parsing
  - Rankings include both ordered list and numeric scores (1-10)
  - Robust parsing with multiple fallback strategies
  - Backwards compatible with legacy "FINAL RANKING:" format

- **Self-Vote Exclusion**: Models' votes for their own responses are excluded from aggregation
  - Prevents self-preference bias
  - Configurable via `LLM_COUNCIL_EXCLUDE_SELF_VOTES` (default: true)
  - Each response still receives N-1 peer reviews

- **XML Sandboxing**: Prompt injection defense for Stage 2
  - Responses wrapped in `<candidate_response>` tags
  - Explicit instruction to ignore embedded commands
  - Protects against adversarial response content

- **Style Normalization (Stage 1.5)**: Optional preprocessing to strengthen anonymization
  - Rewrites responses in neutral style before peer review
  - Removes AI preambles and stylistic fingerprints
  - Configurable via `LLM_COUNCIL_STYLE_NORMALIZATION` (default: false)
  - Uses fast/cheap model for efficiency

- **Consensus/Debate Modes**: Configurable synthesis strategy
  - `consensus` (default): Chairman synthesizes single best answer
  - `debate`: Chairman highlights disagreements and trade-offs
  - Configurable via `LLM_COUNCIL_MODE`

- **Stratified Sampling**: Scalability for large councils
  - Limits reviewers per response to reduce O(N²) complexity
  - Configurable via `LLM_COUNCIL_MAX_REVIEWERS`
  - Recommended: 3 reviewers for councils > 5 models

- **Position Randomization**: Response order shuffled before Stage 2
  - Prevents position bias in peer review

- **Enhanced Metadata**: Council responses now include configuration details
  - Synthesis mode, self-vote settings, council size
  - Aggregate rankings with scores and vote counts

### Changed

- Updated default council models to latest versions:
  - GPT-5.1, Gemini 3 Pro Preview, Claude Sonnet 4.5, Grok 4
- Default chairman changed to Gemini 3 Pro Preview
- Stage 3 now receives aggregate rankings for better synthesis context

### Fixed

- Ranking aggregation now correctly parses JSON structure
- Position bias reduced via response order randomization

## [0.1.0] - 2024-11-28

### Added

- Initial MCP server release
- 3-stage council process (collect, rank, synthesize)
- OpenRouter integration for multi-model access
- User-configurable model selection via env vars and config file
- Graceful degradation when individual models fail
- PyPI package distribution
- GitHub Actions CI/CD pipeline
