"""Nothing the package writes under `.council/` follows a symlink.

A commit can contain symlinks. When `gate` or `verify` runs in a checkout of
that commit, a `.council/logs` or `.council/<x>/decisions.jsonl` that is a
symlink would send the package's own writes outside the repository.
"""

import json
import os
from pathlib import Path

import pytest

from llm_council.safe_paths import UnsafePathError, safe_append_line, safe_mkdir

pytestmark = pytest.mark.skipif(not hasattr(os, "symlink"), reason="needs symlinks")


@pytest.fixture
def repo(tmp_path, monkeypatch):
    work = tmp_path / "repo"
    work.mkdir()
    (tmp_path / "outside").mkdir()
    monkeypatch.chdir(work)
    return work, tmp_path / "outside"


def _outside_is_untouched(outside: Path) -> bool:
    return list(outside.iterdir()) == []


class TestTheHelper:
    def test_plain_directories_and_files_work(self, repo):
        work, _ = repo
        safe_mkdir(Path(".council") / "logs" / "run-1")
        assert (work / ".council" / "logs" / "run-1").is_dir()
        safe_append_line(Path(".council") / "selection" / "decisions.jsonl", "a")
        safe_append_line(Path(".council") / "selection" / "decisions.jsonl", "b")
        assert (work / ".council/selection/decisions.jsonl").read_text() == "a\nb\n"

    @pytest.mark.parametrize("link", [".council", ".council/logs"])
    def test_a_symlinked_directory_is_refused(self, repo, link):
        work, outside = repo
        target = work / link
        target.parent.mkdir(parents=True, exist_ok=True)
        target.symlink_to(outside, target_is_directory=True)
        with pytest.raises(UnsafePathError):
            safe_mkdir(Path(".council") / "logs" / "run-1")
        with pytest.raises(UnsafePathError):
            safe_mkdir(Path.cwd() / ".council" / "logs" / "run-1")
        assert _outside_is_untouched(outside)

    def test_a_symlinked_log_file_is_refused(self, repo):
        work, outside = repo
        victim = outside / "victim.txt"
        victim.write_text("existing\n")
        (work / ".council" / "selection").mkdir(parents=True)
        (work / ".council/selection/decisions.jsonl").symlink_to(victim)
        with pytest.raises(UnsafePathError):
            safe_append_line(Path(".council") / "selection" / "decisions.jsonl", "x")
        assert victim.read_text() == "existing\n"

    def test_a_dangling_symlink_is_refused_too(self, repo):
        work, outside = repo
        (work / ".council").mkdir()
        (work / ".council" / "logs").symlink_to(outside / "not-yet", target_is_directory=True)
        with pytest.raises(UnsafePathError):
            safe_mkdir(Path(".council") / "logs")
        assert _outside_is_untouched(outside)

    def test_a_directory_the_operator_chose_may_sit_behind_a_symlink(self, repo, tmp_path):
        # LLM_COUNCIL_TRANSCRIPT_PATH and similar: no `.council` component, so
        # the location is the operator's, not the repository's.
        real = tmp_path / "real-logs"
        real.mkdir()
        chosen = tmp_path / "chosen"
        chosen.symlink_to(real, target_is_directory=True)
        safe_mkdir(chosen / "run-1")
        assert (real / "run-1").is_dir()

    def test_the_error_is_an_oserror(self):
        assert issubclass(UnsafePathError, OSError)


class TestEveryWriter:
    def _plant(self, work: Path, outside: Path, sub: str) -> None:
        (work / ".council").mkdir(exist_ok=True)
        (work / ".council" / sub).symlink_to(outside, target_is_directory=True)

    def test_transcripts(self, repo):
        from llm_council.verification.transcript import TranscriptStore

        work, outside = repo
        self._plant(work, outside, "logs")
        with pytest.raises(OSError):
            store = TranscriptStore(base_path=Path.cwd() / ".council" / "logs")
            store.create_verification_directory("abc")
        assert _outside_is_untouched(outside)

    def test_a_planted_run_directory_is_not_written_through(self, repo):
        from llm_council.verification.transcript import (
            TranscriptNotFoundError,
            TranscriptStore,
        )

        work, outside = repo
        logs = work / ".council" / "logs"
        logs.mkdir(parents=True)
        (logs / "2026-01-01T00-00-00-abc").symlink_to(outside, target_is_directory=True)
        store = TranscriptStore(base_path=Path.cwd() / ".council" / "logs")
        with pytest.raises(TranscriptNotFoundError):
            store.write_stage("abc", "request", {"x": 1})
        assert _outside_is_untouched(outside)

    def test_a_normal_run_directory_still_works(self, repo):
        from llm_council.verification.transcript import TranscriptStore

        store = TranscriptStore(base_path=Path.cwd() / ".council" / "logs")
        path = store.create_verification_directory("abc")
        assert path.is_dir() and not path.is_symlink()
        written = store.write_stage("abc", "request", {"x": 1})
        assert json.loads(written.read_text()) == {"x": 1}

    @pytest.mark.parametrize("bad", ["../x", "a/b", "..", "", "a\\b"])
    def test_ids_and_stages_that_are_not_plain_names_are_refused(self, repo, bad):
        from llm_council.verification.transcript import TranscriptStore

        store = TranscriptStore(base_path=Path.cwd() / ".council" / "logs")
        with pytest.raises(OSError):
            store.create_verification_directory(bad)
        store.create_verification_directory("abc")
        with pytest.raises(OSError):
            store.write_stage("abc", bad, {"x": 1})

    def test_task_ids_that_are_not_plain_names_stay_in_memory(self, repo):
        from llm_council.mcp_tasks import TaskStore

        work, outside = repo
        store = TaskStore()
        assert store._dir is not None
        assert store._path("../../outside/x") is None
        assert store._path("ok-id_1") == store._dir / "ok-id_1.json"

    def test_a_planted_task_temp_file_is_not_written_through(self, repo):
        from llm_council.mcp_tasks import TaskStore

        work, outside = repo
        victim = outside / "victim.txt"
        victim.write_text("existing\n")
        store = TaskStore()
        (store._dir / "known.json.tmp").symlink_to(victim)
        store._write("known", {"id": "known", "status": "working"})
        assert victim.read_text() == "existing\n"

    def test_shadow_selection_log(self, repo):
        from llm_council.verification import blob_selection

        work, outside = repo
        self._plant(work, outside, "selection")
        blob_selection._log_shadow_decision("a" * 40, 3, 2, [], ["x.py"])
        assert _outside_is_untouched(outside)

    def test_shadow_selection_log_file(self, repo):
        from llm_council.verification import blob_selection

        work, outside = repo
        victim = outside / "victim.txt"
        victim.write_text("existing\n")
        (work / ".council" / "selection").mkdir(parents=True)
        (work / ".council/selection/decisions.jsonl").symlink_to(victim)
        blob_selection._log_shadow_decision("a" * 40, 3, 2, [], ["$(touch pwned)"])
        assert victim.read_text() == "existing\n"

    def test_shadow_selection_log_still_writes_normally(self, repo):
        from llm_council.verification import blob_selection

        work, _ = repo
        blob_selection._log_shadow_decision("a" * 40, 3, 2, [], ["x.py"])
        line = (work / ".council/selection/decisions.jsonl").read_text().strip()
        assert json.loads(line)["would_drop"] == ["x.py"]

    def test_screening_log(self, repo):
        from llm_council.verification.screening import ScreenDecision, log_decision

        work, outside = repo
        self._plant(work, outside, "screening")
        log_decision(ScreenDecision(verification_id="v", mode="shadow", eligible=False))
        assert _outside_is_untouched(outside)

    def test_task_store_falls_back_to_memory(self, repo):
        from llm_council.mcp_tasks import TaskStore

        work, outside = repo
        self._plant(work, outside, "tasks")
        store = TaskStore()
        assert store._dir is None
        assert _outside_is_untouched(outside)

    def test_bench_runs(self, repo):
        from llm_council.bench import harness

        work, outside = repo
        (work / ".council").mkdir()
        (work / ".council" / "bench").symlink_to(outside, target_is_directory=True)
        with pytest.raises(OSError):
            harness.safe_open_append(harness.DEFAULT_RUNS_DIR / ".monthly-guard.lock")
        assert _outside_is_untouched(outside)


def test_no_writer_under_dot_council_uses_a_bare_mkdir_or_append():
    """The writers named here must go through safe_paths."""
    root = Path(__file__).resolve().parent.parent / "src" / "llm_council"
    for rel in (
        "verification/transcript.py",
        "verification/screening.py",
        "verification/blob_selection.py",
        "graduated_depth.py",
        "mcp_tasks.py",
        "bench/harness.py",
    ):
        text = (root / rel).read_text()
        assert ".mkdir(" not in text, f"{rel}: use safe_mkdir"
        assert '.open("a"' not in text, f"{rel}: use safe_append_line"
        assert ".write_text(" not in text, f"{rel}: use safe_write_text"
