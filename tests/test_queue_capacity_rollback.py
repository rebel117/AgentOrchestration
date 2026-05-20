"""Regression tests for queue capacity limiter rollback (issue #123).

Covers: transactional enqueue with capacity reservation, rollback on
failure, idempotent retries, capacity release on complete/fail, and
edge cases around over-commitment and duplicate jobs.
"""

import asyncio
import logging
import pytest

from src.orchestrator.scheduler import (
    CapacityExceededError,
    PriorityQueue,
    TaskScheduler,
)


class TestPriorityQueue:
    """Sanity checks for the underlying priority queue."""

    def test_empty_pop_returns_none(self):
        pq = PriorityQueue()
        assert pq.pop() is None

    def test_empty_peek_returns_none(self):
        pq = PriorityQueue()
        assert pq.peek() is None

    def test_push_pop_order(self):
        pq = PriorityQueue()
        pq.push("low", priority=1)
        pq.push("high", priority=10)
        assert pq.pop() == "high"
        assert pq.pop() == "low"

    def test_len(self):
        pq = PriorityQueue()
        assert len(pq) == 0
        pq.push("a")
        assert len(pq) == 1


class TestCapacityEnforcement:
    """Queue capacity limits and reservation."""

    def setup_method(self):
        self.scheduler = TaskScheduler(default_capacity=5)
        self.scheduler.set_capacity("limited", 3)

    def test_enqueue_within_capacity(self):
        tid = self.scheduler.enqueue({"type": "test"}, queue="limited")
        assert tid is not None

    def test_enqueue_exceeds_capacity_raises(self):
        for i in range(3):
            self.scheduler.enqueue({"type": f"task-{i}"}, queue="limited")
        with pytest.raises(CapacityExceededError) as exc_info:
            self.scheduler.enqueue({"type": "overflow"}, queue="limited")
        assert "limited" in str(exc_info.value)
        assert exc_info.value.capacity == 3

    def test_default_capacity_applies_to_new_queues(self):
        for i in range(5):
            self.scheduler.enqueue({"type": f"task-{i}"}, queue="default")
        with pytest.raises(CapacityExceededError):
            self.scheduler.enqueue({"type": "overflow"}, queue="default")

    def test_set_capacity_rejects_zero(self):
        with pytest.raises(ValueError):
            self.scheduler.set_capacity("bad", 0)

    def test_set_capacity_rejects_negative(self):
        with pytest.raises(ValueError):
            self.scheduler.set_capacity("bad", -1)

    def test_queue_stats(self):
        self.scheduler.enqueue({"type": "a"}, queue="limited")
        self.scheduler.enqueue({"type": "b"}, queue="limited")
        stats = self.scheduler.queue_stats("limited")
        assert stats["capacity"] == 3
        assert stats["used"] == 2
        assert stats["available"] == 1

    def test_list_queues(self):
        self.scheduler.set_capacity("alpha", 10)
        self.scheduler.enqueue({"type": "x"}, queue="beta")
        queues = self.scheduler.list_queues()
        assert "alpha" in queues
        assert "beta" in queues


class TestCapacityRollback:
    """Core rollback scenario: capacity must be released when enqueue fails."""

    def setup_method(self):
        self.scheduler = TaskScheduler(default_capacity=100)
        self.scheduler.set_capacity("tx-queue", 2)

    def test_rollback_preserves_capacity_after_exception(self):
        """Simulate a failure inside the enqueue transaction path."""
        self.scheduler.enqueue({"type": "t1"}, queue="tx-queue")
        self.scheduler.enqueue({"type": "t2"}, queue="tx-queue")

        with pytest.raises(CapacityExceededError):
            self.scheduler.enqueue({"type": "overflow"}, queue="tx-queue")

        stats = self.scheduler.queue_stats("tx-queue")
        assert stats["used"] == 2

    def test_complete_releases_capacity(self):
        self.scheduler.enqueue({"type": "a"}, queue="tx-queue")
        self.scheduler.enqueue({"type": "b"}, queue="tx-queue")

        task = asyncio.run(self.scheduler.dequeue("tx-queue"))
        assert task is not None

        self.scheduler.complete(task["id"], queue="tx-queue")

        stats = self.scheduler.queue_stats("tx-queue")
        assert stats["used"] == 1
        assert stats["available"] == 1

        tid3 = self.scheduler.enqueue({"type": "c"}, queue="tx-queue")
        assert tid3 is not None

    def test_fail_with_retry_maintains_capacity(self):
        """Failing a task re-enqueues it; capacity stays at 1 slot used."""
        self.scheduler.set_capacity("retry-q", 3)

        self.scheduler.enqueue({"type": "retry-me"}, queue="retry-q")
        task = asyncio.run(self.scheduler.dequeue("retry-q"))

        result = self.scheduler.fail(task["id"], queue="retry-q")
        assert result is True

        stats = self.scheduler.queue_stats("retry-q")
        assert stats["used"] == 1

    def test_fail_max_retries_releases_capacity(self):
        """After max retries exhausted, task is dropped and capacity freed."""
        self.scheduler.set_capacity("drop-q", 3)

        self.scheduler.enqueue({"type": "drop-me"}, queue="drop-q")

        # Dequeue, then fail repeatedly until retries are exhausted
        for attempt in range(self.scheduler._max_retries):
            task = asyncio.run(self.scheduler.dequeue("drop-q"))
            assert task is not None, f"expected task on attempt {attempt}"
            self.scheduler.fail(task["id"], queue="drop-q")

        # After max_retries failures, the task should be dropped
        stats = self.scheduler.queue_stats("drop-q")
        assert stats["used"] == 0

    def test_no_double_release_on_unknown_task(self):
        """Completing or failing an unknown task_id does not release capacity."""
        self.scheduler.set_capacity("safe-q", 5)
        self.scheduler.enqueue({"type": "a"}, queue="safe-q")
        assert self.scheduler.queue_stats("safe-q")["used"] == 1

        assert self.scheduler.complete("nonexistent-id", queue="safe-q") is False
        assert self.scheduler.queue_stats("safe-q")["used"] == 1

        assert self.scheduler.fail("nonexistent-id", queue="safe-q") is False
        assert self.scheduler.queue_stats("safe-q")["used"] == 1


class TestIdempotentRetries:
    """Enqueue with claim_id ensures no duplicate capacity booking."""

    def setup_method(self):
        self.scheduler = TaskScheduler(default_capacity=100)
        self.scheduler.set_capacity("idem-q", 5)

    def test_same_claim_id_returns_same_task(self):
        claim = "claim-abc-123"
        tid1 = self.scheduler.enqueue(
            {"type": "a"}, queue="idem-q", claim_id=claim
        )
        tid2 = self.scheduler.enqueue(
            {"type": "a"}, queue="idem-q", claim_id=claim
        )
        assert tid1 == tid2

    def test_same_claim_id_does_not_double_capacity(self):
        claim = "claim-xyz"
        for _ in range(10):
            self.scheduler.enqueue(
                {"type": "a"}, queue="idem-q", claim_id=claim
            )
        stats = self.scheduler.queue_stats("idem-q")
        assert stats["used"] == 1

    def test_different_claim_ids_each_reserve_capacity(self):
        for i in range(5):
            self.scheduler.enqueue(
                {"type": f"task-{i}"},
                queue="idem-q",
                claim_id=f"claim-{i}",
            )
        with pytest.raises(CapacityExceededError):
            self.scheduler.enqueue(
                {"type": "overflow"},
                queue="idem-q",
                claim_id="claim-6",
            )


class TestNoDuplicateDelivery:
    """Ensure jobs are not duplicated, starved, or delivered under wrong conditions."""

    def setup_method(self):
        self.scheduler = TaskScheduler(default_capacity=100)
        self.scheduler.set_capacity("uniq-q", 10)

    def test_enqueue_dequeue_count_matches(self):
        task_ids = []
        for i in range(5):
            tid = self.scheduler.enqueue({"type": f"t-{i}"}, queue="uniq-q")
            task_ids.append(tid)

        dequeued = []
        for _ in range(5):
            task = asyncio.run(self.scheduler.dequeue("uniq-q"))
            if task:
                dequeued.append(task["id"])

        assert set(dequeued) == set(task_ids)

        task = asyncio.run(self.scheduler.dequeue("uniq-q"))
        assert task is None

    def test_priority_order_preserved(self):
        self.scheduler.enqueue({"type": "low"}, queue="uniq-q", priority=1)
        self.scheduler.enqueue({"type": "high"}, queue="uniq-q", priority=10)
        self.scheduler.enqueue({"type": "mid"}, queue="uniq-q", priority=5)

        first = asyncio.run(self.scheduler.dequeue("uniq-q"))
        assert first["type"] == "high"
        second = asyncio.run(self.scheduler.dequeue("uniq-q"))
        assert second["type"] == "mid"
        third = asyncio.run(self.scheduler.dequeue("uniq-q"))
        assert third["type"] == "low"


class TestLogMessages:
    """Ensure rollback decisions produce observable log output."""

    def test_retry_logs_debug(self, caplog):
        """When a task is re-enqueued for retry, a debug message appears."""
        scheduler = TaskScheduler(default_capacity=100)
        scheduler.set_capacity("log-q", 3)

        scheduler.enqueue({"type": "fill"}, queue="log-q")
        task = asyncio.run(scheduler.dequeue("log-q"))

        with caplog.at_level(logging.DEBUG, logger="src.orchestrator.scheduler"):
            scheduler.fail(task["id"], queue="log-q")

        assert any("log-q" in r.message for r in caplog.records)

    def test_drop_logs_info(self, caplog):
        """When a task is dropped after max retries, an info message appears."""
        scheduler = TaskScheduler(default_capacity=100)
        scheduler.set_capacity("drop-log-q", 3)

        scheduler.enqueue({"type": "x"}, queue="drop-log-q")

        with caplog.at_level(logging.INFO, logger="src.orchestrator.scheduler"):
            for _ in range(scheduler._max_retries):
                task = asyncio.run(scheduler.dequeue("drop-log-q"))
                if task:
                    scheduler.fail(task["id"], queue="drop-log-q")

        assert scheduler.queue_stats("drop-log-q")["used"] == 0
        assert any(
            "dropped" in r.message.lower()
            or "exceeded" in r.message.lower()
            for r in caplog.records
        )
