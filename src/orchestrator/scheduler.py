"""Task Scheduler — Priority-based task queuing and dispatch.

Includes reconcile guard for partial dispatch failures (issue #81):
- Revision tracking for optimistic concurrency control
- Lifecycle state machine with valid transitions
- Guard checks before every state mutation
"""

import asyncio
import heapq
import time
from enum import Enum
from typing import Any, Dict, Optional
from uuid import uuid4

from src.common.errors import AgentOrchestratorError


class TaskLifecycle(Enum):
    QUEUED = "queued"
    DISPATCHED = "dispatched"
    COMPLETED = "completed"
    FAILED = "failed"
    RETRYING = "retrying"


class ReconcileError(AgentOrchestratorError):
    """Raised when a state transition violates the reconcile invariant."""
    def __init__(self, task_id: str, reason: str):
        super().__init__(f"Reconcile guard rejected transition for task {task_id}: {reason}")


# Valid lifecycle transitions
_VALID_TRANSITIONS = {
    TaskLifecycle.QUEUED: {TaskLifecycle.DISPATCHED},
    TaskLifecycle.DISPATCHED: {TaskLifecycle.COMPLETED, TaskLifecycle.FAILED, TaskLifecycle.RETRYING},
    TaskLifecycle.RETRYING: {TaskLifecycle.QUEUED, TaskLifecycle.FAILED},
    TaskLifecycle.COMPLETED: set(),  # terminal
    TaskLifecycle.FAILED: set(),      # terminal
}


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


class TaskScheduler:
    def __init__(self):
        self._queues: Dict[str, PriorityQueue] = {}
        self._scheduled: Dict[str, float] = {}
        self._in_flight: Dict[str, Dict] = {}
        self._revisions: Dict[str, int] = {}
        self._lifecycle: Dict[str, TaskLifecycle] = {}
        self._max_retries = 3

    def _bump_revision(self, task_id: str) -> int:
        rev = self._revisions.get(task_id, 0) + 1
        self._revisions[task_id] = rev
        return rev

    def _get_revision(self, task_id: str) -> int:
        return self._revisions.get(task_id, 0)

    def _check_lifecycle_transition(self, task_id: str, target: TaskLifecycle) -> None:
        current = self._lifecycle.get(task_id)
        if current is None:
            raise ReconcileError(task_id, "no lifecycle state found")
        if target not in _VALID_TRANSITIONS.get(current, set()):
            raise ReconcileError(
                task_id,
                f"invalid transition {current.value} -> {target.value}",
            )

    def _validate_revision(self, task_id: str, expected_revision: int) -> None:
        actual = self._get_revision(task_id)
        if actual != expected_revision:
            raise ReconcileError(
                task_id,
                f"revision mismatch: expected {expected_revision}, actual {actual}",
            )

    def enqueue(self, task: Dict, queue: str = "default", priority: int = 0) -> str:
        task_id = str(uuid4())
        task["id"] = task_id
        task["enqueued_at"] = time.time()
        task["retries"] = 0
        task["_revision"] = 0

        if queue not in self._queues:
            self._queues[queue] = PriorityQueue()
        self._queues[queue].push(task, priority)

        self._revisions[task_id] = 0
        self._lifecycle[task_id] = TaskLifecycle.QUEUED
        return task_id

    def schedule(self, task: Dict, delay: float, queue: str = "default", priority: int = 0) -> str:
        task_id = str(uuid4())
        task["id"] = task_id
        self._scheduled[task_id] = time.time() + delay
        self._revisions[task_id] = 0
        self._lifecycle[task_id] = TaskLifecycle.QUEUED
        return task_id

    async def dequeue(self, queue: str = "default", timeout: float = 1.0) -> Optional[Dict]:
        now = time.time()
        expired = [tid for tid, t in self._scheduled.items() if t <= now]
        for tid in expired:
            task = self._scheduled.pop(tid)
            if task:
                self.enqueue(task, queue)

        if queue in self._queues and len(self._queues[queue]) > 0:
            task = self._queues[queue].pop()
            if task:
                task_id = task["id"]

                # Reconcile guard: verify task is still in QUEUED state
                self._check_lifecycle_transition(task_id, TaskLifecycle.DISPATCHED)

                self._bump_revision(task_id)
                self._lifecycle[task_id] = TaskLifecycle.DISPATCHED
                task["_revision"] = self._get_revision(task_id)

                self._in_flight[task_id] = task
                return task
        return None

    def complete(self, task_id: str, revision: Optional[int] = None) -> bool:
        # Reconcile guard: always check lifecycle even if not in flight
        self._check_lifecycle_transition(task_id, TaskLifecycle.COMPLETED)
        if task_id not in self._in_flight:
            return False
        if revision is not None:
            self._validate_revision(task_id, revision)

        self._bump_revision(task_id)
        self._lifecycle[task_id] = TaskLifecycle.COMPLETED
        self._in_flight.pop(task_id)
        return True

    def fail(self, task_id: str, queue: str = "default", revision: Optional[int] = None) -> bool:
        # Reconcile guard: check lifecycle first
        if revision is not None:
            self._validate_revision(task_id, revision)

        task = self._in_flight.get(task_id)
        if not task:
            # Still validate the lifecycle to catch stale calls
            current = self._lifecycle.get(task_id)
            if current and current != TaskLifecycle.DISPATCHED:
                raise ReconcileError(
                    task_id,
                    f"task not in flight and lifecycle is {current.value}",
                )
            return False

        self._bump_revision(task_id)
        self._in_flight.pop(task_id)

        task["retries"] = task.get("retries", 0) + 1
        if task["retries"] < self._max_retries:
            self._check_lifecycle_transition(task_id, TaskLifecycle.RETRYING)
            self._lifecycle[task_id] = TaskLifecycle.RETRYING

            self._bump_revision(task_id)
            self._lifecycle[task_id] = TaskLifecycle.QUEUED
            task["_revision"] = self._get_revision(task_id)

            if queue not in self._queues:
                self._queues[queue] = PriorityQueue()
            self._queues[queue].push(task, task.get("priority", 0))
            return True
        else:
            self._check_lifecycle_transition(task_id, TaskLifecycle.FAILED)
            self._lifecycle[task_id] = TaskLifecycle.FAILED
            return False

    def get_lifecycle(self, task_id: str) -> Optional[str]:
        state = self._lifecycle.get(task_id)
        return state.value if state else None

    def get_revision(self, task_id: str) -> Optional[int]:
        return self._revisions.get(task_id)
