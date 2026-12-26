"""Tests for retry and resilience utilities."""

import asyncio

import pytest

import raganything.resilience as resilience_module
from raganything.resilience import CircuitBreaker, async_retry, retry


class TestSyncRetry:
    def test_succeeds_first_try(self):
        call_count = 0

        @retry(max_attempts=3, base_delay=0.01)
        def good_func():
            nonlocal call_count
            call_count += 1
            return "ok"

        assert good_func() == "ok"
        assert call_count == 1

    def test_retries_on_transient_error(self):
        call_count = 0

        @retry(
            max_attempts=3,
            base_delay=0.01,
            retryable_exceptions=[ConnectionError],
        )
        def flaky_func():
            nonlocal call_count
            call_count += 1
            if call_count < 3:
                raise ConnectionError("transient")
            return "recovered"

        assert flaky_func() == "recovered"
        assert call_count == 3

    def test_raises_after_max_attempts(self):
        @retry(
            max_attempts=2,
            base_delay=0.01,
            retryable_exceptions=[ConnectionError],
        )
        def always_fail():
            raise ConnectionError("permanent")

        with pytest.raises(ConnectionError, match="permanent"):
            always_fail()

    def test_does_not_retry_non_retryable(self):
        call_count = 0

        @retry(
            max_attempts=3,
            base_delay=0.01,
            retryable_exceptions=[ConnectionError],
        )
        def type_error_func():
            nonlocal call_count
            call_count += 1
            raise TypeError("not retryable")

        with pytest.raises(TypeError):
            type_error_func()
        assert call_count == 1

    def test_on_retry_callback(self):
        retries_seen = []

        def on_retry_cb(exc, attempt, delay):
            retries_seen.append((type(exc).__name__, attempt))

        call_count = 0

        @retry(
            max_attempts=3,
            base_delay=0.01,
            retryable_exceptions=[OSError],
            on_retry=on_retry_cb,
        )
        def flaky():
            nonlocal call_count
            call_count += 1
            if call_count < 3:
                raise OSError("oops")
            return "ok"

        assert flaky() == "ok"
        assert len(retries_seen) == 2
        assert retries_seen[0] == ("OSError", 1)
        assert retries_seen[1] == ("OSError", 2)

    def test_jitter_respects_max_delay(self, monkeypatch):
        call_count = 0
        retry_delays = []

        monkeypatch.setattr("random.uniform", lambda *_args: 0.5)
        monkeypatch.setattr(resilience_module.time, "sleep", lambda _delay: None)

        @retry(
            max_attempts=2,
            base_delay=2.0,
            max_delay=1.0,
            jitter=True,
            retryable_exceptions=[ConnectionError],
            on_retry=lambda _exc, _attempt, delay: retry_delays.append(delay),
        )
        def flaky_func():
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                raise ConnectionError("transient")
            return "recovered"

        assert flaky_func() == "recovered"
        assert retry_delays == [1.0]


class TestAsyncRetry:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("callback_kind", ["coroutine", "task", "awaitable"])
    @pytest.mark.parametrize("callback_fails", [False, True])
    async def test_waits_for_callback_result(self, callback_kind, callback_fails):
        events = []
        tasks = []
        callback_error = RuntimeError("retry callback failed")

        async def complete_callback():
            await asyncio.sleep(0)
            events.append("callback")
            if callback_fails:
                raise callback_error

        class CallbackResult:
            def __await__(self):
                return complete_callback().__await__()

        def on_retry(_exc, _attempt, _delay):
            if callback_kind == "awaitable":
                return CallbackResult()
            if callback_kind == "task":
                task = asyncio.create_task(complete_callback())
                tasks.append(task)
                return task
            return complete_callback()

        @async_retry(max_attempts=2, base_delay=0, jitter=False, on_retry=on_retry)
        async def operation():
            events.append("attempt")
            if events == ["attempt"]:
                raise ConnectionError("transient")
            return "recovered"

        try:
            if callback_fails:
                with pytest.raises(RuntimeError) as caught:
                    await operation()
                assert caught.value is callback_error
                assert events == ["attempt", "callback"]
            else:
                assert await operation() == "recovered"
                assert events == ["attempt", "callback", "attempt"]
        finally:
            await asyncio.gather(*tasks, return_exceptions=True)

    @pytest.mark.asyncio
    async def test_propagates_failed_future_callback(self):
        future = asyncio.get_running_loop().create_future()
        callback_error = RuntimeError("retry callback future failed")
        future.set_exception(callback_error)
        attempts = []

        @async_retry(
            max_attempts=2,
            base_delay=0,
            jitter=False,
            on_retry=lambda *_args: future,
        )
        async def operation():
            attempts.append(1)
            if len(attempts) == 1:
                raise ConnectionError("transient")
            return "recovered"

        try:
            with pytest.raises(RuntimeError) as caught:
                await operation()
            assert caught.value is callback_error
            assert len(attempts) == 1
        finally:
            future.exception()

    @pytest.mark.asyncio
    async def test_succeeds_first_try(self):
        call_count = 0

        @async_retry(max_attempts=3, base_delay=0.01)
        async def good_func():
            nonlocal call_count
            call_count += 1
            return "ok"

        assert await good_func() == "ok"
        assert call_count == 1

    @pytest.mark.asyncio
    async def test_retries_on_transient_error(self):
        call_count = 0

        @async_retry(
            max_attempts=3,
            base_delay=0.01,
            retryable_exceptions=[ConnectionError],
        )
        async def flaky_func():
            nonlocal call_count
            call_count += 1
            if call_count < 3:
                raise ConnectionError("transient")
            return "recovered"

        assert await flaky_func() == "recovered"
        assert call_count == 3

    @pytest.mark.asyncio
    async def test_raises_after_max_attempts(self):
        @async_retry(
            max_attempts=2,
            base_delay=0.01,
            retryable_exceptions=[TimeoutError],
        )
        async def always_fail():
            raise TimeoutError("permanent")

        with pytest.raises(TimeoutError, match="permanent"):
            await always_fail()

    @pytest.mark.asyncio
    async def test_jitter_respects_max_delay(self, monkeypatch):
        call_count = 0
        retry_delays = []

        async def no_sleep(_delay):
            return None

        monkeypatch.setattr("random.uniform", lambda *_args: 0.5)
        monkeypatch.setattr(resilience_module.asyncio, "sleep", no_sleep)

        @async_retry(
            max_attempts=2,
            base_delay=2.0,
            max_delay=1.0,
            jitter=True,
            retryable_exceptions=[ConnectionError],
            on_retry=lambda _exc, _attempt, delay: retry_delays.append(delay),
        )
        async def flaky_func():
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                raise ConnectionError("transient")
            return "recovered"

        assert await flaky_func() == "recovered"
        assert retry_delays == [1.0]


class TestRetryParameterValidation:
    @pytest.mark.parametrize("decorator", [retry, async_retry])
    @pytest.mark.parametrize("name", ["base_delay", "max_delay", "exponential_base"])
    @pytest.mark.parametrize("value", [float("nan"), float("inf")])
    def test_non_finite_backoff_rejected(self, decorator, name, value):
        with pytest.raises(ValueError, match=name):
            decorator(**{name: value})

    def test_retry_rejects_invalid_max_attempts(self):
        with pytest.raises(ValueError, match="max_attempts"):

            @retry(max_attempts=0)
            def _func():
                return "ok"

        with pytest.raises(ValueError, match="max_attempts"):

            @retry(max_attempts=-1)
            def _func2():
                return "ok"

    def test_retry_rejects_invalid_delays(self):
        with pytest.raises(ValueError, match="base_delay and max_delay"):

            @retry(base_delay=-1.0)
            def _func():
                return "ok"

        with pytest.raises(ValueError, match="base_delay and max_delay"):

            @retry(max_delay=-5.0)
            def _func2():
                return "ok"

    @pytest.mark.asyncio
    async def test_async_retry_rejects_invalid_max_attempts(self):
        with pytest.raises(ValueError, match="max_attempts"):

            @async_retry(max_attempts=0)
            async def _afunc():
                return "ok"

        with pytest.raises(ValueError, match="max_attempts"):

            @async_retry(max_attempts=-1)
            async def _afunc2():
                return "ok"

    @pytest.mark.asyncio
    async def test_async_retry_rejects_invalid_delays(self):
        with pytest.raises(ValueError, match="base_delay and max_delay"):

            @async_retry(base_delay=-1.0)
            async def _afunc():
                return "ok"

        with pytest.raises(ValueError, match="base_delay and max_delay"):

            @async_retry(max_delay=-5.0)
            async def _afunc2():
                return "ok"


class TestRetryDefaults:
    def test_default_retry_does_not_retry_oserror_subclasses(self):
        call_count = 0

        @retry(max_attempts=3, base_delay=0.01)
        def func():
            nonlocal call_count
            call_count += 1
            # Local filesystem error: should not be treated as a transient
            # network failure by default.
            raise FileNotFoundError("no such file")

        with pytest.raises(FileNotFoundError):
            func()
        # Only the initial call should have been attempted.
        assert call_count == 1


class TestCircuitBreaker:
    def test_empty_failure_exceptions_does_not_open(self):
        cb = CircuitBreaker(failure_threshold=1, failure_exceptions=[])

        @cb
        def fail_func():
            raise ConnectionError("not counted")

        for _ in range(2):
            with pytest.raises(ConnectionError, match="not counted"):
                fail_func()
            assert cb.state == "closed"

    def test_closed_state_allows_calls(self):
        cb = CircuitBreaker(failure_threshold=3, name="test")

        @cb
        def ok_func():
            return "ok"

        assert ok_func() == "ok"
        assert cb.state == "closed"

    def test_opens_after_threshold(self):
        cb = CircuitBreaker(failure_threshold=2, reset_timeout=0.1, name="test")

        @cb
        def fail_func():
            raise ConnectionError("fail")

        for _ in range(2):
            with pytest.raises(ConnectionError):
                fail_func()

        assert cb.state == "open"

        with pytest.raises(CircuitBreaker.CircuitBreakerOpen):
            fail_func()

    def test_half_open_after_timeout(self):
        import time

        cb = CircuitBreaker(failure_threshold=1, reset_timeout=0.05, name="test")

        @cb
        def fail_func():
            raise ConnectionError("fail")

        with pytest.raises(ConnectionError):
            fail_func()

        assert cb.state == "open"
        time.sleep(0.06)
        assert cb.state == "half-open"

    def test_failure_threshold_resets_outside_window(self):
        import time

        cb = CircuitBreaker(failure_threshold=2, reset_timeout=0.05, name="test")

        @cb
        def fail_func():
            raise ConnectionError("fail")

        with pytest.raises(ConnectionError):
            fail_func()

        time.sleep(0.06)

        with pytest.raises(ConnectionError):
            fail_func()

        assert cb.state == "closed"
        assert cb._failure_count == 1

    def test_resets_on_success(self):
        cb = CircuitBreaker(failure_threshold=3, name="test")
        cb._failure_count = 2

        @cb
        def ok_func():
            return "ok"

        ok_func()
        assert cb._failure_count == 0
        assert cb.state == "closed"

    def test_application_error_does_not_trip_breaker(self):
        cb = CircuitBreaker(failure_threshold=1, reset_timeout=0.1, name="test")

        @cb
        def buggy():
            # Local programming error, not an upstream/network failure.
            raise TypeError("bug")

        # The error propagates, but the breaker should remain closed and not
        # count this as an upstream failure.
        with pytest.raises(TypeError):
            buggy()

        assert cb.state == "closed"
        assert cb._failure_count == 0

    def test_half_open_allows_single_trial_call(self):
        import threading
        import time

        cb = CircuitBreaker(failure_threshold=1, reset_timeout=0.05, name="test")

        @cb
        def fail_once():
            raise ConnectionError("fail")

        # Open the breaker with a single failure.
        with pytest.raises(ConnectionError):
            fail_once()
        assert cb.state == "open"

        # Wait for half-open transition.
        time.sleep(0.06)
        assert cb.state == "half-open"

        executed = 0
        results: list[str] = []
        errors: list[Exception] = []

        @cb
        def trial():
            nonlocal executed
            executed += 1
            # Keep the trial in-flight long enough for concurrent calls to hit the gate.
            time.sleep(0.05)
            return "ok"

        def worker():
            try:
                res = trial()
                results.append(res)
            except CircuitBreaker.CircuitBreakerOpen as exc:
                errors.append(exc)

        threads = [threading.Thread(target=worker) for _ in range(5)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        # Exactly one trial call should have been executed successfully.
        assert executed == 1
        assert results == ["ok"]
        # The remaining concurrent calls during half-open are rejected.
        assert len(errors) == 4


class TestAsyncCircuitBreaker:
    @pytest.mark.asyncio
    async def test_empty_failure_exceptions_does_not_open(self):
        cb = CircuitBreaker(failure_threshold=1, failure_exceptions=[])

        @cb.async_call
        async def fail_func():
            raise ConnectionError("not counted")

        for _ in range(2):
            with pytest.raises(ConnectionError, match="not counted"):
                await fail_func()
            assert cb.state == "closed"

    @pytest.mark.asyncio
    @pytest.mark.parametrize("cancel_with_timeout", [False, True])
    async def test_cancelled_half_open_trial_allows_next_trial(
        self, cancel_with_timeout
    ):
        import asyncio

        cb = CircuitBreaker(failure_threshold=1, reset_timeout=0, name="test")
        cb.record_failure()
        started = asyncio.Event()

        @cb.async_call
        async def blocked_trial():
            started.set()
            await asyncio.Event().wait()

        @cb.async_call
        async def recovered():
            return "recovered"

        task = asyncio.create_task(blocked_trial())
        try:
            await started.wait()
            with pytest.raises(CircuitBreaker.CircuitBreakerOpen):
                await recovered()
        finally:
            if cancel_with_timeout:
                with pytest.raises(asyncio.TimeoutError):
                    await asyncio.wait_for(task, timeout=0)
            else:
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task

        # Cancellation must neither count as an upstream failure nor close the
        # breaker without a successful recovery probe.
        assert cb.state == "half-open"
        assert cb._failure_count == 1
        assert await recovered() == "recovered"
        assert cb.state == "closed"
        assert cb._failure_count == 0

    @pytest.mark.asyncio
    async def test_cancelled_closed_call_does_not_count_as_failure(self):
        import asyncio

        cb = CircuitBreaker(failure_threshold=2, name="test")

        @cb.async_call
        async def cancelled():
            raise asyncio.CancelledError

        with pytest.raises(asyncio.CancelledError):
            await cancelled()

        assert cb.state == "closed"
        assert cb._failure_count == 0

    @pytest.mark.asyncio
    @pytest.mark.parametrize("older_call_is_trial", [False, True])
    async def test_cancelled_older_call_does_not_release_current_trial(
        self, older_call_is_trial
    ):
        import asyncio

        cb = CircuitBreaker(failure_threshold=1, reset_timeout=0, name="test")
        started = asyncio.Queue()
        release = asyncio.Event()

        @cb.async_call
        async def blocked_call(label):
            started.put_nowait(label)
            await release.wait()
            return label

        @cb.async_call
        async def extra_call():
            return "extra"

        if older_call_is_trial:
            cb.record_failure()
        older = asyncio.create_task(blocked_call("older"))
        current = None
        try:
            assert await started.get() == "older"
            # An earlier in-flight call can complete after this call was
            # admitted, changing the state before a new recovery probe starts.
            cb.record_success()
            cb.record_failure()
            current = asyncio.create_task(blocked_call("current"))
            assert await started.get() == "current"

            older.cancel()
            with pytest.raises(asyncio.CancelledError):
                await older

            with pytest.raises(CircuitBreaker.CircuitBreakerOpen):
                await extra_call()

            release.set()
            assert await current == "current"
            assert cb.state == "closed"
        finally:
            for task in (older, current):
                if task is not None and not task.done():
                    task.cancel()
                    with pytest.raises(asyncio.CancelledError):
                        await task


@pytest.mark.parametrize("base_delay, jitter", [(1.0, False), (1, True)])
def test_capped_retry_does_not_overflow(monkeypatch, base_delay, jitter):
    delays = []
    monkeypatch.setattr(resilience_module.time, "sleep", delays.append)
    calls = 0

    @retry(
        max_attempts=350,
        base_delay=base_delay,
        max_delay=0.0,
        exponential_base=10.0,
        jitter=jitter,
    )
    def operation():
        nonlocal calls
        calls += 1
        if calls < 350:
            raise ConnectionError("retry")
        return "recovered"

    assert operation() == "recovered"
    assert delays == [0.0] * 349


@pytest.mark.asyncio
@pytest.mark.parametrize("base_delay, jitter", [(1.0, False), (1, True)])
async def test_capped_async_retry_does_not_overflow(monkeypatch, base_delay, jitter):
    delays = []

    async def sleep(delay):
        delays.append(delay)

    monkeypatch.setattr(resilience_module.asyncio, "sleep", sleep)
    calls = 0

    @async_retry(
        max_attempts=350,
        base_delay=base_delay,
        max_delay=0.0,
        exponential_base=10.0,
        jitter=jitter,
    )
    async def operation():
        nonlocal calls
        calls += 1
        if calls < 350:
            raise ConnectionError("retry")
        return "recovered"

    assert await operation() == "recovered"
    assert delays == [0.0] * 349
