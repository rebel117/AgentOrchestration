"""Task Scheduler — Priority-based task queuing and dispatch."""

import heapq
import logging
import time
from contextlib import contextmanager
from typing import Any, Dict, List, Optional
from uuid import uuid4

logger = logging.getLogger(__name__)


class PriorityQueue:
    def __init__(self):
        self._queue = []
        self._counter = 0

    def push(self, item: Any, priority: int = 0) -> None:
        heapq.heappush(self._queue, (-priority, self._counter, item))
        self._counter += 1

    def pop(self) -> Optional[Any]:
        if self._queue:
            return heapq.heappop(self._queue)[2]
        return None

    def peek(self) -> Optional[Any]:
        if self._queue:
            return self._queue[0][2]
        return None

    def __len__(self) -> int:
        return len(self._queue)


class CapacityExceededError(Exception):
    """Raised when enqueue exceeds the queue capacity."""
    def __init__(self, queue_name: str, capacity: int, used: int):
        self.queue_name = queue_name
        self.capacity = capacity
        self.used = used
        super().__init__(
            f"Queue '{queue_name}' at capacity: {used}/{capacity}"
        )


class TaskScheduler:
    def __init__(self, default_capacity: int = 1000):
        self._queues: Dict[str, PriorityQueue] = {}
        self._scheduled: Dict[str, float] = {}
        self._in_flight: Dict[str, Dict] = {}
        self._max_retries = 3
        # Capacity tracking per queue
        self._capacity: Dict[str, int] = {}
        self._used: Dict[str, int] = {}
        self._default_capacity = default_capacity
        # Idempotency tracking: claim_id -> task_id
        self._claims: Dict[str, str] = {}

    def set_capacity(self, queue: str, capacity: int) -> None:
        """Set maximum capacity for a named queue."""
        if capacity < 1:
            raise ValueError(f"Capacity must be >= 1, got {capacity}")
        self._capacity[queue] = capacity
        self._used.setdefault(queue, 0)

    def _get_capacity(self, queue: str) -> int:
        return self._capacity.get(queue, self._default_capacity)

    def _get_used(self, queue: str) -> int:
        return self._used.get(queue, 0)

    def _reserve(self, queue: str, count: int = 1) -> None:
        """Reserve capacity slots. Raises CapacityExceededError if full."""
        cap = self._get_capacity(queue)
        used = self._get_used(queue)
        if used + count > cap:
            raise CapacityExceededError(queue, cap, used)
        self._used[queue] = used + count

    def _release(self, queue: str, count: int = 1) -> None:
        """Release capacity slots back to the pool."""
        used = self._used.get(queue, 0)
        self._used[queue] = max(0, used - count)

    @contextmanager
    def _enqueue_transaction(self, queue: str):
        """Context manager that reserves capacity on enter and releases on exception.

        If the body raises or the guard is never committed, capacity is rolled
        back so the slot is not leaked.

        Usage:
            with self._enqueue_transaction(queue) as guard:
                # do work — if this raises, capacity is rolled back
                guard.commit()
        """
        self._reserve(queue)
        committed = False

        class _Guard:
            def commit(inner_self):
                nonlocal committed
                committed = True

        try:
            yield _Guard()
        except Exception:
            if not committed:
                self._release(queue)
                logger.debug(
                    "Enqueue transaction rolled back, capacity released "
                    "for queue '%s'", queue
                )
            raise
        else:
            if not committed:
                self._release(queue)

    def enqueue(self, task: Dict, queue: str = "default", priority: int = 0,
                claim_id: Optional[str] = None) -> str:
        """Enqueue a task with capacity enforcement and idempotent retries.

        Args:
            task: Task payload dict.
            queue: Named queue to enqueue into.
            priority: Higher = dequeued first.
            claim_id: Optional idempotency key. If the same claim_id was
                      already enqueued, the previous task_id is returned
                      without double-booking capacity.

        Returns:
            The task ID.

        Raises:
            CapacityExceededError: If the queue is full.
        """
        # Idempotency check — if we already processed this claim, skip
        if claim_id and claim_id in self._claims:
            return self._claims[claim_id]

        with self._enqueue_transaction(queue) as guard:
            task_id = str(uuid4())
            task["id"] = task_id
            task["enqueued_at"] = time.time()
            if "retries" not in task:
                task["retries"] = 0

            if queue not in self._queues:
                self._queues[queue] = PriorityQueue()
                self._used.setdefault(queue, 1)  # already reserved in _enqueue_transaction
            self._queues[queue].push(task, priority)

            if claim_id:
                self._claims[claim_id] = task_id

            guard.commit()

        return task_id

    def schedule(self, task: Dict, delay: float, queue: str = "default",
                 priority: int = 0) -> str:
        task_id = str(uuid4())
        task["id"] = task_id
        self._scheduled[task_id] = time.time() + delay
        return task_id

    async def dequeue(self, queue: str = "default",
                      timeout: float = 1.0) -> Optional[Dict]:
        now = time.time()
        expired = [tid for tid, t in self._scheduled.items() if t <= now]
        for tid in expired:
            task = self._scheduled.pop(tid)
            if task:
                self.enqueue(task, queue)

        if queue in self._queues and len(self._queues[queue]) > 0:
            task = self._queues[queue].pop()
            if task:
                self._in_flight[task["id"]] = task
                return task
        return None

    def complete(self, task_id: str, queue: str = "default") -> bool:
        """Mark a task as completed and release its capacity slot."""
        task = self._in_flight.pop(task_id, None)
        if task:
            self._release(queue)
            return True
        return False

    def fail(self, task_id: str, queue: str = "default") -> bool:
        """Handle a failed task — re-enqueue for retry or drop.

        Capacity is released from the in-flight slot. If the task still has
        retries left, it is re-enqueued (which re-reserves capacity). If max
        retries are exhausted, the slot stays released.

        Returns:
            True if the task was re-enqueued for retry, False if dropped.
        """
        task = self._in_flight.pop(task_id, None)
        if not task:
            return False

        # Release the in-flight capacity first
        self._release(queue)

        task["retries"] = task.get("retries", 0) + 1
        if task["retries"] < self._max_retries:
            # Re-enqueue for retry (reserves a fresh capacity slot)
            if queue not in self._queues:
                self._queues[queue] = PriorityQueue()
            self._queues[queue].push(task, task.get("priority", 0))
            self._reserve(queue)
            logger.debug(
                "Task %s retry %d/%d re-enqueued on queue '%s'",
                task_id, task["retries"], self._max_retries, queue,
            )
            return True
        else:
            logger.info(
                "Task %s exceeded max retries (%d), dropped from queue '%s'",
                task_id, self._max_retries, queue,
            )
            return False

    def queue_stats(self, queue: str = "default") -> Dict[str, int]:
        """Return capacity statistics for a queue."""
        return {
            "capacity": self._get_capacity(queue),
            "used": self._get_used(queue),
            "available": self._get_capacity(queue) - self._get_used(queue),
            "in_flight": sum(
                1 for t in self._in_flight.values()
                if t.get("_queue", queue) == queue
            ),
        }

    def list_queues(self) -> List[str]:
        """Return names of all known queues."""
        return list(set(list(self._queues.keys()) + list(self._capacity.keys())))
