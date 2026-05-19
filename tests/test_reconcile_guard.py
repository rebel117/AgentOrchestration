"""Regression tests for reconcile queue/state divergence guard (issue #81).

Covers: partial dispatch failures, stale transitions, revision mismatch,
duplicate dispatch, and retry lifecycle.
"""

import asyncio
import pytest

from src.orchestrator.scheduler import (
    TaskScheduler,
    TaskLifecycle,
    ReconcileError,
)


class TestReconcileGuard:
    """Tests that the scheduler enforces the partial dispatch failures invariant."""

    def setup_method(self):
        self.scheduler = TaskScheduler()

    # --- revision tracking ---

    def test_revision_starts_at_zero(self):
        tid = self.scheduler.enqueue({"type": "test"})
        assert self.scheduler.get_revision(tid) == 0

    def test_revision_bumps_on_dispatch(self):
        tid = self.scheduler.enqueue({"type": "test"})
        asyncio.run(self.scheduler.dequeue())
        assert self.scheduler.get_revision(tid) == 1

    def test_revision_bumps_on_complete(self):
        tid = self.scheduler.enqueue({"type": "test"})
        task = asyncio.run(self.scheduler.dequeue())
        self.scheduler.complete(task["id"])
        assert self.scheduler.get_revision(tid) == 2

    # --- lifecycle transitions ---

    def test_lifecycle_queued_after_enqueue(self):
        tid = self.scheduler.enqueue({"type": "test"})
        assert self.scheduler.get_lifecycle(tid) == "queued"

    def test_lifecycle_dispatched_after_dequeue(self):
        tid = self.scheduler.enqueue({"type": "test"})
        asyncio.run(self.scheduler.dequeue())
        assert self.scheduler.get_lifecycle(tid) == "dispatched"

    def test_lifecycle_completed_after_complete(self):
        tid = self.scheduler.enqueue({"type": "test"})
        asyncio.run(self.scheduler.dequeue())
        self.scheduler.complete(tid)
        assert self.scheduler.get_lifecycle(tid) == "completed"

    def test_lifecycle_retrying_then_queued_after_fail(self):
        tid = self.scheduler.enqueue({"type": "test"})
        asyncio.run(self.scheduler.dequeue())
        # fail() should move to retrying -> queued
        result = self.scheduler.fail(tid)
        assert result is True
        assert self.scheduler.get_lifecycle(tid) == "queued"

    def test_lifecycle_failed_after_max_retries(self):
        tid = self.scheduler.enqueue({"type": "test"})
        for _ in range(self.scheduler._max_retries):
            asyncio.run(self.scheduler.dequeue())
            self.scheduler.fail(tid)
        assert self.scheduler.get_lifecycle(tid) == "failed"

    # --- reconcile guard: stale / duplicate transitions ---

    def test_double_complete_raises_reconcile_error(self):
        tid = self.scheduler.enqueue({"type": "test"})
        asyncio.run(self.scheduler.dequeue())
        self.scheduler.complete(tid)
        with pytest.raises(ReconcileError):
            self.scheduler.complete(tid)

    def test_complete_without_dequeue_raises_reconcile_error(self):
        tid = self.scheduler.enqueue({"type": "test"})
        # task was never dequeued, so lifecycle is still "queued"
        with pytest.raises(ReconcileError):
            self.scheduler.complete(tid)

    def test_fail_without_dequeue_raises_reconcile_error(self):
        tid = self.scheduler.enqueue({"type": "test"})
        with pytest.raises(ReconcileError):
            self.scheduler.fail(tid)

    def test_dequeue_completed_task_raises_reconcile_error(self):
        """Simulate a stale dispatch attempt after the task was already completed."""
        tid = self.scheduler.enqueue({"type": "test"})
        task = asyncio.run(self.scheduler.dequeue())
        self.scheduler.complete(task["id"])
        # Manually inject the task back into the queue to simulate stale dispatch
        self.scheduler._lifecycle[tid] = TaskLifecycle.COMPLETED
        self.scheduler._queues["default"].push({"id": tid, "type": "test", "retries": 0}, 0)
        with pytest.raises(ReconcileError):
            asyncio.run(self.scheduler.dequeue())

    # --- revision mismatch guard ---

    def test_complete_with_stale_revision_raises(self):
        tid = self.scheduler.enqueue({"type": "test"})
        task = asyncio.run(self.scheduler.dequeue())
        stale_rev = task["_revision"] - 1  # simulate stale
        with pytest.raises(ReconcileError):
            self.scheduler.complete(tid, revision=stale_rev)

    def test_fail_with_stale_revision_raises(self):
        tid = self.scheduler.enqueue({"type": "test"})
        task = asyncio.run(self.scheduler.dequeue())
        stale_rev = task["_revision"] - 1
        with pytest.raises(ReconcileError):
            self.scheduler.fail(tid, revision=stale_rev)

    # --- partial dispatch failure simulation ---

    def test_partial_dispatch_failure_requeues_correctly(self):
        """Simulate: dispatch succeeds on first task, fails on second,
        second gets re-queued and eventually completes."""
        t1 = self.scheduler.enqueue({"type": "alpha"}, priority=10)
        t2 = self.scheduler.enqueue({"type": "beta"}, priority=5)

        task1 = asyncio.run(self.scheduler.dequeue())
        assert task1["type"] == "alpha"

        task2 = asyncio.run(self.scheduler.dequeue())
        assert task2["type"] == "beta"

        # task1 completes normally
        self.scheduler.complete(t1)
        assert self.scheduler.get_lifecycle(t1) == "completed"

        # task2 fails and gets re-queued
        self.scheduler.fail(t2)
        assert self.scheduler.get_lifecycle(t2) == "queued"

        # task2 re-dispatched
        task2_retry = asyncio.run(self.scheduler.dequeue())
        assert task2_retry["id"] == t2
        assert task2_retry["retries"] == 1
        self.scheduler.complete(t2)
        assert self.scheduler.get_lifecycle(t2) == "completed"

    def test_concurrent_dequeue_does_not_duplicate(self):
        """Two sequential dequeues of the same task should fail on the second."""
        tid = self.scheduler.enqueue({"type": "single"})
        asyncio.run(self.scheduler.dequeue())
        # Queue is now empty, nothing to dequeue
        result = asyncio.run(self.scheduler.dequeue())
        assert result is None

    # --- existing tests still pass ---

    def test_enqueue_task(self):
        task_id = self.scheduler.enqueue({"type": "test", "payload": {}})
        assert task_id is not None

    def test_dequeue_task(self):
        self.scheduler.enqueue({"type": "test", "payload": {"data": 1}})
        task = asyncio.run(self.scheduler.dequeue())
        assert task is not None
        assert task["type"] == "test"

    def test_enqueue_multiple_priorities(self):
        self.scheduler.enqueue({"type": "low"}, priority=1)
        self.scheduler.enqueue({"type": "high"}, priority=10)
        task = asyncio.run(self.scheduler.dequeue())
        assert task["type"] == "high"

    def test_complete_task(self):
        self.scheduler.enqueue({"type": "test"})
        task = asyncio.run(self.scheduler.dequeue())
        assert self.scheduler.complete(task["id"])

    def test_fail_task_with_retry(self):
        self.scheduler.enqueue({"type": "test"})
        task = asyncio.run(self.scheduler.dequeue())
        assert self.scheduler.fail(task["id"])
