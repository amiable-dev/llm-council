"""#799: a required check installs from the lockfile.

On 2026-12-17 a new mypy release failed the required `Test` check on master and
on every open pull request, because that job installed whatever versions were
newest. A required check must change only when this repository changes, so
every job in `ci.yml` installs from `uv.lock` and runs its tools inside that
environment. Newest versions are still tried, on a schedule, by
`latest-deps.yml`, which no pull request waits for.
"""

from pathlib import Path

import pytest
import yaml

WORKFLOWS = Path(__file__).resolve().parent.parent / ".github" / "workflows"
TOOLS = ("pytest", "ruff", "mypy")


def _load(name):
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))


def _triggers(workflow):
    # PyYAML reads a bare `on:` key as the boolean True.
    return workflow.get("on", workflow.get(True))


def _run_lines(job):
    for step in job["steps"]:
        for line in str(step.get("run", "")).splitlines():
            if line.strip():
                yield line.strip()


CI_JOBS = _load("ci.yml")["jobs"]


@pytest.mark.parametrize("job_id", sorted(CI_JOBS))
def test_every_ci_job_installs_from_the_lockfile(job_id):
    lines = list(_run_lines(CI_JOBS[job_id]))
    unlocked = [line for line in lines if "pip install" in line]
    assert not unlocked, f"{job_id} installs outside the lockfile: {unlocked}"
    assert any(line.startswith("uv sync --locked") for line in lines), (
        f"{job_id} does not install from uv.lock"
    )


@pytest.mark.parametrize("job_id", sorted(CI_JOBS))
def test_every_ci_job_runs_its_tools_in_the_locked_environment(job_id):
    """A bare `pytest` would run whatever is on the runner's PATH, not what
    `uv sync` installed."""
    bare = [line for line in _run_lines(CI_JOBS[job_id]) if line.split()[0] in TOOLS]
    assert not bare, f"{job_id} runs a tool outside `uv run --no-sync`: {bare}"


def test_newest_versions_are_still_tried_but_never_on_a_pull_request():
    workflow = _load("latest-deps.yml")
    triggers = _triggers(workflow)
    assert "schedule" in triggers
    assert "pull_request" not in triggers and "push" not in triggers
    lines = [line for job in workflow["jobs"].values() for line in _run_lines(job)]
    assert not any("--locked" in line for line in lines), "this job exists to ignore the lock"
    assert any("pytest" in line for line in lines)
