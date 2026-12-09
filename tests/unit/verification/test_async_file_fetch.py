"""
Unit tests for async file fetching in verification API (issue #303).

TDD Red Phase: Tests for async subprocess operations that don't block event loop.

These tests verify that:
1. File fetching uses async subprocess (not blocking subprocess.run)
2. Multiple concurrent file fetches don't block each other
3. Timeouts work correctly with async operations
"""

import asyncio
import time
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from llm_council.verification import git_queries  # patch where read (#720)


class TestAsyncFileFetching:
    """Tests for async file content fetching."""

    @pytest.mark.asyncio
    async def test_fetch_file_is_async(self):
        """File fetching should be awaitable (async function)."""
        from llm_council.verification.api import _fetch_file_at_commit_async

        # Should be a coroutine function
        assert asyncio.iscoroutinefunction(_fetch_file_at_commit_async)

    @pytest.mark.asyncio
    async def test_fetch_file_returns_content_and_truncation_flag(self):
        """Async fetch should return (content, was_truncated) tuple."""
        from llm_council.verification.api import _fetch_file_at_commit_async

        # Use a known commit and file
        content, truncated = await _fetch_file_at_commit_async("HEAD", "pyproject.toml")

        assert isinstance(content, str)
        assert isinstance(truncated, bool)
        assert len(content) > 0
        assert "[project]" in content  # pyproject.toml should have this

    @pytest.mark.asyncio
    async def test_fetch_file_handles_missing_file(self):
        """Should return error message for missing files, not crash."""
        from llm_council.verification.api import _fetch_file_at_commit_async

        content, truncated = await _fetch_file_at_commit_async("HEAD", "nonexistent/file/path.py")

        assert "[Error:" in content
        assert truncated is False

    @pytest.mark.asyncio
    async def test_fetch_file_handles_invalid_commit(self):
        """Should return error message for invalid commits."""
        from llm_council.verification.api import _fetch_file_at_commit_async

        content, truncated = await _fetch_file_at_commit_async(
            "invalidcommitsha123", "pyproject.toml"
        )

        assert "[Error:" in content
        assert truncated is False

    @pytest.mark.asyncio
    async def test_fetch_file_error_includes_git_stderr(self):
        """#584: stderr was read on a non-zero return code but then discarded —
        the returned error message never included git's own explanation, only
        a generic "could not read" string. The actual git error is far more
        useful for diagnosing why a fetch failed."""
        from llm_council.verification.api import _fetch_file_at_commit_async

        content, _truncated = await _fetch_file_at_commit_async(
            "invalidcommitsha123", "pyproject.toml"
        )

        assert "invalid object name" in content.lower() or "fatal" in content.lower(), (
            f"expected git's actual stderr in the error message; got: {content!r}"
        )

    @pytest.mark.asyncio
    async def test_fetch_file_truncates_large_files(self):
        """Large files should be truncated to MAX_FILE_CHARS via streaming read."""
        from llm_council.verification.api import (
            _fetch_file_at_commit_async,
            MAX_FILE_CHARS,
        )

        # Mock a large file response with streaming behavior
        # Content must be significantly larger than MAX_FILE_CHARS to trigger truncation
        large_content = b"x" * (MAX_FILE_CHARS + 10000)
        read_position = 0

        async def mock_read(size: int) -> bytes:
            """Simulate streaming read returning chunks."""
            nonlocal read_position
            chunk = large_content[read_position : read_position + size]
            read_position += size
            return chunk

        # Create mock stdout that simulates streaming read
        mock_stdout = MagicMock()
        mock_stdout.read = mock_read  # This is an async function

        mock_stderr = MagicMock()
        mock_stderr.read = AsyncMock(return_value=b"")

        mock_proc = MagicMock()
        mock_proc.stdout = mock_stdout
        mock_proc.stderr = mock_stderr
        # returncode will be -9 (killed) or we can ignore it since truncation sets it
        mock_proc.returncode = 0  # Normal exit before we kill it
        mock_proc.kill = MagicMock()
        mock_proc.wait = AsyncMock()

        with (
            patch(
                "llm_council.verification.git_queries._get_git_root_async",
                new_callable=AsyncMock,
                return_value="/mock/root",
            ),
            patch(
                "llm_council.verification.git_queries._get_git_semaphore",
                new_callable=AsyncMock,
                return_value=asyncio.Semaphore(10),
            ),
            patch(
                "asyncio.create_subprocess_exec",
                new_callable=AsyncMock,
                return_value=mock_proc,
            ),
        ):
            content, truncated = await _fetch_file_at_commit_async("HEAD", "large_file.txt")

            assert truncated is True
            assert len(content) <= MAX_FILE_CHARS + 100  # Allow for truncation message
            assert "truncated" in content.lower()
            # Verify process was killed to avoid buffering remaining data
            mock_proc.kill.assert_called()


class TestConcurrentFileFetching:
    """Tests for concurrent file fetching without blocking."""

    @pytest.mark.asyncio
    async def test_concurrent_fetches_dont_block_each_other(self):
        """Multiple concurrent fetches should run in parallel, not serially.

        #585: the previous version of this test compared real wall-clock
        timing against a 1.5x margin — inherently flaky under CI load or
        scheduling variance. This version proves concurrency deterministically:
        each mocked subprocess call waits on a shared barrier that only
        releases once all `concurrency_count` calls have started. If the
        fetches were secretly serialized, the first call would block forever
        waiting for the others to start (which never happens one at a time),
        so a bug shows up as a bounded timeout, not a flaky margin.
        """
        from llm_council.verification import file_ops as api

        # Must stay below MAX_CONCURRENT_GIT_OPS (10): the real semaphore caps
        # concurrent slot usage, so a barrier count >= the semaphore limit
        # would deadlock against the semaphore itself, not prove anything.
        concurrency_count = 3
        entered = 0
        all_entered = asyncio.Event()
        entered_lock = asyncio.Lock()

        async def fake_exec(*args, **kwargs):
            nonlocal entered
            async with entered_lock:
                entered += 1
                if entered == concurrency_count:
                    all_entered.set()
            await asyncio.wait_for(all_entered.wait(), timeout=2.0)

            proc = MagicMock()
            proc.returncode = 0
            proc.stdout = MagicMock()
            proc.stdout.read = AsyncMock(side_effect=[b"content", b""])
            proc.stderr = MagicMock()
            proc.stderr.read = AsyncMock(return_value=b"")
            proc.wait = AsyncMock()
            proc.kill = MagicMock()
            return proc

        files = ["a.py", "b.py", "c.py"]
        with (
            patch.object(
                git_queries, "_get_git_root_async", new_callable=AsyncMock, return_value="/mock/root"
            ),
            patch.object(
                git_queries,
                "_get_git_semaphore",
                new_callable=AsyncMock,
                return_value=asyncio.Semaphore(10),
            ),
            patch("asyncio.create_subprocess_exec", side_effect=fake_exec),
        ):
            results = await asyncio.gather(
                *[api._fetch_file_at_commit_async("HEAD", f) for f in files]
            )

        assert entered == concurrency_count
        assert len(results) == concurrency_count
        # If the fetches were secretly serialized, only the LAST one to enter
        # would ever see `all_entered` set before its own 2s timeout — the
        # earlier ones would time out, and _fetch_file_at_commit_async's own
        # graceful error handling turns that into an "[Error: ...]" result
        # rather than a raised exception. Checking counts alone can't catch
        # this (a serialized run still eventually reaches entered==3); only
        # checking that every result is real content proves true concurrency.
        assert all(content == "content" for content, _truncated in results), (
            f"a serialized (non-concurrent) run would time out early callers "
            f"into an error result instead of real content: {results!r}"
        )

    @pytest.mark.asyncio
    async def test_fetch_files_for_verification_is_async(self):
        """The multi-file fetch function should be async."""
        from llm_council.verification.api import _fetch_files_for_verification_async

        assert asyncio.iscoroutinefunction(_fetch_files_for_verification_async)

    @pytest.mark.asyncio
    async def test_fetch_files_returns_formatted_content(self):
        """Multi-file fetch should return formatted markdown sections."""
        from llm_council.verification.api import _fetch_files_for_verification_async

        content = await _fetch_files_for_verification_async(
            "HEAD",
            ["pyproject.toml"],
        )

        assert "### pyproject.toml" in content
        assert "```" in content  # Code block


class TestAsyncTimeout:
    """Tests for timeout handling in async operations."""

    @pytest.mark.asyncio
    async def test_fetch_respects_timeout(self):
        """File fetch should timeout after configured duration."""
        from llm_council.verification.api import (
            _fetch_file_at_commit_async,
            ASYNC_SUBPROCESS_TIMEOUT,
        )

        # Mock a slow streaming read that takes longer than the timeout
        async def slow_read(size: int) -> bytes:
            await asyncio.sleep(ASYNC_SUBPROCESS_TIMEOUT + 1)  # Exceed timeout
            return b"content"

        # Create mock stdout that simulates slow streaming read
        mock_stdout = MagicMock()
        mock_stdout.read = slow_read

        mock_stderr = MagicMock()
        mock_stderr.read = AsyncMock(return_value=b"")

        mock_proc = MagicMock()
        mock_proc.stdout = mock_stdout
        mock_proc.stderr = mock_stderr
        mock_proc.returncode = 0
        mock_proc.kill = MagicMock()
        mock_proc.wait = AsyncMock()

        with (
            patch(
                "llm_council.verification.git_queries._get_git_root_async",
                new_callable=AsyncMock,
                return_value="/mock/root",
            ),
            patch(
                "llm_council.verification.git_queries._get_git_semaphore",
                new_callable=AsyncMock,
                return_value=asyncio.Semaphore(10),
            ),
            patch(
                "asyncio.create_subprocess_exec",
                new_callable=AsyncMock,
                return_value=mock_proc,
            ),
            # Override the timeout to a short value for testing
            patch("llm_council.verification.git_queries.ASYNC_SUBPROCESS_TIMEOUT", 0.1),
        ):
            content, truncated = await _fetch_file_at_commit_async("HEAD", "file.txt")

            # Should have timed out and returned error
            assert "[Error:" in content or "Timeout" in content
            # Process should have been killed
            mock_proc.kill.assert_called()


class TestProcessExitDeadlock:
    """Regression tests for the classic Python subprocess pipe deadlock:
    stdout=PIPE + stderr=PIPE with only stdout drained can leave the child
    blocked writing to a full, unread stderr pipe. It can produce all of
    stdout (EOF) yet never actually terminate — and proc.wait() had no
    timeout, so a single pathological file (LFS smudge chatter, submodule
    warnings, CRLF notices — anything writing enough to stderr) could hang
    verify() for its full remaining lifetime with zero cap, entirely outside
    the ADR-040 global deadline (file fetching runs before that wrapper is
    ever reached).
    """

    @pytest.mark.asyncio
    async def test_fetch_does_not_hang_if_process_never_exits_after_stdout_eof(self):
        """stdout reaches EOF normally, but the process itself never exits
        (simulating it being stuck writing to a full stderr pipe). The whole
        fetch must return within a bounded time, not hang indefinitely."""
        from llm_council.verification.file_ops import _fetch_file_at_commit_async

        async def mock_read(size: int) -> bytes:
            return b""  # immediate EOF — stdout already fully produced

        mock_stdout = MagicMock()
        mock_stdout.read = mock_read
        mock_stderr = MagicMock()
        mock_stderr.read = AsyncMock(return_value=b"")

        mock_proc = MagicMock()
        mock_proc.stdout = mock_stdout
        mock_proc.stderr = mock_stderr
        mock_proc.returncode = 0
        mock_proc.kill = MagicMock()

        async def never_returns():
            await asyncio.Event().wait()  # blocks forever — the stuck process

        mock_proc.wait = never_returns

        with (
            patch(
                "llm_council.verification.git_queries._get_git_root_async",
                new_callable=AsyncMock,
                return_value="/mock/root",
            ),
            patch(
                "llm_council.verification.git_queries._get_git_semaphore",
                new_callable=AsyncMock,
                return_value=asyncio.Semaphore(10),
            ),
            patch(
                "asyncio.create_subprocess_exec",
                new_callable=AsyncMock,
                return_value=mock_proc,
            ),
            patch("llm_council.verification.git_queries.ASYNC_SUBPROCESS_TIMEOUT", 0.2),
        ):
            # Outer bound is a TEST safety net (so an unfixed regression fails
            # fast instead of hanging the suite) — the fix should make the
            # inner call itself return well within this.
            content, truncated = await asyncio.wait_for(
                _fetch_file_at_commit_async("HEAD", "file.txt"), timeout=3.0
            )
            assert "[Error:" in content
            assert truncated is False
            mock_proc.kill.assert_called()

    @pytest.mark.asyncio
    async def test_fetch_does_not_hang_after_kill_if_process_wont_die(self):
        """The timeout-path proc.wait() (after a kill() from the read-loop
        timeout) must ALSO be bounded — a SIGKILL'd process should reap
        promptly, but this must not rely on that being instantaneous."""
        from llm_council.verification.file_ops import _fetch_file_at_commit_async

        async def slow_read(size: int) -> bytes:
            await asyncio.sleep(999)  # never resolves within the read-loop timeout
            return b""

        mock_stdout = MagicMock()
        mock_stdout.read = slow_read
        mock_stderr = MagicMock()
        mock_stderr.read = AsyncMock(return_value=b"")

        mock_proc = MagicMock()
        mock_proc.stdout = mock_stdout
        mock_proc.stderr = mock_stderr
        mock_proc.returncode = 0
        mock_proc.kill = MagicMock()

        async def never_returns():
            await asyncio.Event().wait()

        mock_proc.wait = never_returns

        with (
            patch(
                "llm_council.verification.git_queries._get_git_root_async",
                new_callable=AsyncMock,
                return_value="/mock/root",
            ),
            patch(
                "llm_council.verification.git_queries._get_git_semaphore",
                new_callable=AsyncMock,
                return_value=asyncio.Semaphore(10),
            ),
            patch(
                "asyncio.create_subprocess_exec",
                new_callable=AsyncMock,
                return_value=mock_proc,
            ),
            patch("llm_council.verification.git_queries.ASYNC_SUBPROCESS_TIMEOUT", 0.2),
        ):
            content, truncated = await asyncio.wait_for(
                _fetch_file_at_commit_async("HEAD", "file.txt"), timeout=3.0
            )
            assert "[Error:" in content
            assert truncated is False


class TestPathValidation:
    """Tests for path validation security."""

    def test_rejects_absolute_paths(self):
        """Should reject absolute paths."""
        from llm_council.verification.api import _validate_file_path

        assert _validate_file_path("/etc/passwd") is False
        assert _validate_file_path("\\Windows\\System32") is False

    def test_rejects_path_traversal(self):
        """Should reject path traversal attempts."""
        from llm_council.verification.api import _validate_file_path

        assert _validate_file_path("../secret.txt") is False
        assert _validate_file_path("foo/../../../etc/passwd") is False
        assert _validate_file_path("..") is False

    def test_rejects_null_bytes(self):
        """Should reject null byte injection."""
        from llm_council.verification.api import _validate_file_path

        assert _validate_file_path("file.txt\x00.jpg") is False

    def test_accepts_valid_paths(self):
        """Should accept valid relative paths."""
        from llm_council.verification.api import _validate_file_path

        assert _validate_file_path("src/main.py") is True
        assert _validate_file_path("tests/test_file.py") is True
        assert _validate_file_path("README.md") is True

    def test_accepts_filenames_merely_containing_dotdot_substring(self):
        """#584: a bare `if ".." in file_path` over-rejects legitimate
        filenames that just happen to contain the substring `..` without
        it being an actual `..` path COMPONENT — e.g. `version..txt`. Only a
        genuine `..` traversal component must be rejected, not any file
        containing the two characters somewhere in its name."""
        from llm_council.verification.api import _validate_file_path

        assert _validate_file_path("version..txt") is True
        assert _validate_file_path("docs/my..notes.md") is True

    def test_still_rejects_traversal_disguised_inside_a_longer_path(self):
        """The segment-based fix must not regress detection of a real `..`
        component anywhere in the path, not just at the start."""
        from llm_council.verification.api import _validate_file_path

        assert _validate_file_path("src/../../etc/passwd") is False
        assert _validate_file_path("a/b/../../../c") is False

    @pytest.mark.asyncio
    async def test_fetch_rejects_invalid_paths(self):
        """Fetch should return error for invalid paths."""
        from llm_council.verification.api import _fetch_file_at_commit_async

        content, truncated = await _fetch_file_at_commit_async("HEAD", "../secret.txt")
        assert "[Error:" in content
        assert "Invalid file path" in content


class TestConcurrencyLimiting:
    """Tests for concurrency limiting via semaphore."""

    @pytest.mark.asyncio
    async def test_semaphore_limits_concurrent_operations(self):
        """Semaphore should limit concurrent git operations to MAX_CONCURRENT_GIT_OPS.

        #585: the previous version of this test only checked that `sem` is
        an `asyncio.Semaphore` instance — it never verified the bound itself,
        so a semaphore created with the wrong count (or no real limiting at
        all) would still pass. This exercises the actual limiting behavior:
        acquire it exactly `MAX_CONCURRENT_GIT_OPS` times without blocking,
        then confirm the NEXT acquire genuinely blocks.
        """
        from llm_council.verification.api import MAX_CONCURRENT_GIT_OPS, _get_git_semaphore

        sem = await _get_git_semaphore()
        assert sem is not None
        assert isinstance(sem, asyncio.Semaphore)

        acquired = 0
        try:
            for _ in range(MAX_CONCURRENT_GIT_OPS):
                await asyncio.wait_for(sem.acquire(), timeout=1.0)
                acquired += 1

            # All permits are held; one more acquire must block, not succeed.
            with pytest.raises(asyncio.TimeoutError):
                await asyncio.wait_for(sem.acquire(), timeout=0.2)
        finally:
            for _ in range(acquired):
                sem.release()

    @pytest.mark.asyncio
    async def test_max_concurrent_git_ops_is_reasonable(self):
        """MAX_CONCURRENT_GIT_OPS should be a reasonable limit."""
        from llm_council.verification.api import MAX_CONCURRENT_GIT_OPS

        # Should be between 1 and 50 (reasonable for preventing DoS)
        assert 1 <= MAX_CONCURRENT_GIT_OPS <= 50, (
            f"MAX_CONCURRENT_GIT_OPS={MAX_CONCURRENT_GIT_OPS} should be between 1 and 50"
        )


class TestStreamingMemoryBounded:
    """Tests for memory-bounded streaming read (DoS protection)."""

    @pytest.mark.asyncio
    async def test_streaming_read_doesnt_buffer_entire_file(self):
        """Streaming should read in chunks, not buffer entire file."""
        from llm_council.verification.api import MAX_FILE_CHARS

        # Track actual bytes read by chunks
        bytes_read_tracker: list = []
        large_content = b"x" * (MAX_FILE_CHARS * 2)  # 2x max to ensure truncation
        read_pos = 0

        async def tracking_read(size: int) -> bytes:
            """Track each read call size."""
            nonlocal read_pos
            chunk = large_content[read_pos : read_pos + size]
            read_pos += size
            bytes_read_tracker.append(len(chunk))
            return chunk

        # Create mock stdout that simulates streaming read
        mock_stdout = MagicMock()
        mock_stdout.read = tracking_read

        mock_stderr = MagicMock()
        mock_stderr.read = AsyncMock(return_value=b"")

        mock_proc = MagicMock()
        mock_proc.stdout = mock_stdout
        mock_proc.stderr = mock_stderr
        mock_proc.returncode = 0
        # What had been read when the process was killed. Bytes read AFTER the
        # kill are the drain that lets the pipe close (see
        # tests/test_git_show_large_file_hang.py): they are discarded, never
        # kept, so they are not part of the memory bound this test is about.
        read_at_kill: list = []
        mock_proc.kill = MagicMock(side_effect=lambda: read_at_kill.append(sum(bytes_read_tracker)))
        mock_proc.wait = AsyncMock()

        with (
            patch(
                "llm_council.verification.git_queries._get_git_root_async",
                new_callable=AsyncMock,
                return_value="/mock/root",
            ),
            patch(
                "llm_council.verification.git_queries._get_git_semaphore",
                new_callable=AsyncMock,
                return_value=asyncio.Semaphore(10),
            ),
            patch(
                "asyncio.create_subprocess_exec",
                new_callable=AsyncMock,
                return_value=mock_proc,
            ),
        ):
            from llm_council.verification.api import _fetch_file_at_commit_async

            content, truncated = await _fetch_file_at_commit_async("HEAD", "huge_file.txt")

            # Should have read in chunks (8KB each based on implementation)
            assert len(bytes_read_tracker) > 1, "Should read in multiple chunks"
            # Bytes read before the kill should be approximately
            # MAX_FILE_CHARS + 1 (for the truncation check)...
            assert read_at_kill, "process should be killed once the limit is reached"
            assert read_at_kill[0] <= MAX_FILE_CHARS + 8192 + 1, (
                f"Should not buffer entire file: read {read_at_kill[0]} bytes before the kill"
            )
            # ...and nothing read afterwards is kept.
            assert len(content) <= MAX_FILE_CHARS + 200
            assert truncated is True

    @pytest.mark.asyncio
    async def test_process_killed_on_large_file_truncation(self):
        """Process should be killed when large file is truncated to save resources."""
        from llm_council.verification.api import MAX_FILE_CHARS

        # Content must be significantly larger than MAX_FILE_CHARS to trigger truncation
        large_content = b"x" * (MAX_FILE_CHARS + 10000)
        read_pos = 0

        async def mock_read(size: int) -> bytes:
            nonlocal read_pos
            chunk = large_content[read_pos : read_pos + size]
            read_pos += size
            return chunk

        # Create mock stdout that simulates streaming read
        mock_stdout = MagicMock()
        mock_stdout.read = mock_read

        mock_stderr = MagicMock()
        mock_stderr.read = AsyncMock(return_value=b"")

        mock_proc = MagicMock()
        mock_proc.stdout = mock_stdout
        mock_proc.stderr = mock_stderr
        mock_proc.returncode = 0
        mock_proc.kill = MagicMock()
        mock_proc.wait = AsyncMock()

        with (
            patch(
                "llm_council.verification.git_queries._get_git_root_async",
                new_callable=AsyncMock,
                return_value="/mock/root",
            ),
            patch(
                "llm_council.verification.git_queries._get_git_semaphore",
                new_callable=AsyncMock,
                return_value=asyncio.Semaphore(10),
            ),
            patch(
                "asyncio.create_subprocess_exec",
                new_callable=AsyncMock,
                return_value=mock_proc,
            ),
        ):
            from llm_council.verification.api import _fetch_file_at_commit_async

            await _fetch_file_at_commit_async("HEAD", "large_file.txt")

            # Process should have been killed
            mock_proc.kill.assert_called_once()


class TestEventLoopNotBlocked:
    """Tests that event loop is not blocked by file operations."""

    @pytest.mark.asyncio
    async def test_event_loop_remains_responsive(self):
        """The fetch must not starve the event loop while it runs (#588).

        The original version could not fail: it ran the fetch and a
        flag-setter under `asyncio.gather`, then asserted the flag was set.
        `gather` waits for BOTH, so the setter always completed and the flag
        was always True — even if the fetch had frozen the loop for ten
        seconds first. A guard on the invariant the async design exists to
        protect, providing no protection.

        A second attempt (parking the mocked read on an `asyncio.Event` that a
        concurrent task must set) was ALSO insufficient, and was verified so:
        synchronous blocking placed *before* the await simply delayed
        everything and then completed, because the loop was free again by the
        time the event mattered. Liveness alone cannot see starvation that has
        already ended.

        What can: sampling. A heartbeat ticks on a short interval throughout
        the fetch, and the largest gap between ticks is the longest the loop
        went unserviced. Synchronous blocking anywhere in the fetch path
        shows up directly as an oversized gap.

        On the flakiness this must not reintroduce (#585): that test compared
        two similar real durations against a 1.5x margin, so ordinary
        scheduling noise could flip it. This compares mocked work of roughly
        zero against a one-second bound — three orders of magnitude of
        headroom. It distinguishes "the loop was serviced" from "the loop was
        frozen", not "fast" from "slow".
        """
        from llm_council.verification import file_ops

        # Generous relative to the mocked work (~0ms); tight relative to any
        # blocking call worth catching.
        MAX_UNSERVICED_SECONDS = 1.0

        ticks: list = []
        stop = asyncio.Event()

        async def heartbeat():
            while not stop.is_set():
                ticks.append(time.monotonic())
                await asyncio.sleep(0.005)

        # A few chunks, each preceded by a short ASYNC wait. The awaits keep
        # the loop free by construction, so they give the heartbeat a window
        # to sample without themselves creating gaps — anything that widens a
        # gap has to come from the code under test.
        chunks = [b"chunk-one", b"chunk-two", b"chunk-three", b""]

        async def mock_read(size: int) -> bytes:
            await asyncio.sleep(0.02)
            return chunks.pop(0) if chunks else b""

        mock_stdout = MagicMock()
        mock_stdout.read = mock_read
        mock_stderr = MagicMock()
        mock_stderr.read = AsyncMock(return_value=b"")

        mock_proc = MagicMock()
        mock_proc.stdout = mock_stdout
        mock_proc.stderr = mock_stderr
        mock_proc.returncode = 0
        mock_proc.kill = MagicMock()
        mock_proc.wait = AsyncMock()

        beat = asyncio.create_task(heartbeat())
        await asyncio.sleep(0)  # let the heartbeat register a first tick
        try:
            with (
                patch.object(
                    git_queries, "_get_git_root_async", new_callable=AsyncMock, return_value="/mock"
                ),
                patch.object(
                    git_queries,
                    "_get_git_semaphore",
                    new_callable=AsyncMock,
                    return_value=asyncio.Semaphore(10),
                ),
                patch(
                    "asyncio.create_subprocess_exec",
                    new_callable=AsyncMock,
                    return_value=mock_proc,
                ),
            ):
                await file_ops._fetch_file_at_commit_async("HEAD", "some/file.py")
        finally:
            # Never let heartbeat cleanup mask an exception from the fetch:
            # this `finally` runs on the failure path too (#620 review).
            stop.set()
            try:
                await beat
            except Exception:  # pragma: no cover - cleanup must not shadow
                pass

        assert len(ticks) >= 2, "heartbeat never sampled; the test proves nothing"
        gaps = [b - a for a, b in zip(ticks, ticks[1:])]
        worst = max(gaps)
        assert worst < MAX_UNSERVICED_SECONDS, (
            f"event loop went unserviced for {worst:.2f}s during the fetch "
            f"(bound {MAX_UNSERVICED_SECONDS}s) — something in the fetch path "
            "is blocking rather than awaiting"
        )

    @pytest.mark.asyncio
    async def test_uses_asyncio_subprocess_not_sync(self):
        """Should use asyncio.create_subprocess_exec for file content fetching."""
        from llm_council.verification.api import _fetch_file_at_commit_async

        # Mock streaming read behavior
        read_called = False

        async def mock_read(size: int) -> bytes:
            nonlocal read_called
            if read_called:
                return b""  # EOF
            read_called = True
            return b"content"

        # Patch async subprocess and git root helper
        with (
            patch("asyncio.create_subprocess_exec") as mock_async,
            patch(
                "llm_council.verification.git_queries._get_git_root_async",
                new_callable=AsyncMock,
                return_value="/mock/root",
            ),
            patch(
                "llm_council.verification.git_queries._get_git_semaphore",
                new_callable=AsyncMock,
                return_value=asyncio.Semaphore(10),
            ),
        ):
            mock_stdout = AsyncMock()
            mock_stdout.read = mock_read
            mock_stderr = AsyncMock()
            mock_stderr.read = AsyncMock(return_value=b"")

            mock_proc = AsyncMock()
            mock_proc.stdout = mock_stdout
            mock_proc.stderr = mock_stderr
            mock_proc.returncode = 0
            mock_proc.wait = AsyncMock()
            mock_async.return_value = mock_proc

            await _fetch_file_at_commit_async("HEAD", "file.txt")

            # Async subprocess should be called for file content
            assert mock_async.called, "Should use asyncio.create_subprocess_exec"
            # Verify cwd was passed (for CWD independence)
            assert mock_async.call_args.kwargs.get("cwd") == "/mock/root"
