"""Task Scheduler — Priority-based task queuing and dispatch."""

import asyncio
import heapq
import time
from typing import Any, Dict, Optional
from uuid import uuid4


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
        self._max_retries = 3

    def enqueue(self, task: Dict, queue: str = "default", priority: int = 0) -> str:
        task_id = str(uuid4())
        task["id"] = task_id
        task["enqueued_at"] = time.time()
        task["retries"] = 0

        if queue not in self._queues:
            self._queues[queue] = PriorityQueue()
        self._queues[queue].push(task, priority)
        return task_id

    def schedule(self, task: Dict, delay: float, queue: str = "default", priority: int = 0) -> str:
        task_id = str(uuid4())
        task["id"] = task_id
        self._scheduled[task_id] = time.time() + delay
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
                self._in_flight[task["id"]] = task
                return task
        return None

    def complete(self, task_id: str) -> bool:
        return self._in_flight.pop(task_id, None) is not None

    def fail(self, task_id: str, queue: str = "default") -> bool:
        task = self._in_flight.pop(task_id, None)
        if task:
            task["retries"] += 1
            if task["retries"] < self._max_retries:
                self.enqueue(task, queue, priority=task.get("priority", 0))
                return True
        return False



import threading
import hashlib
from collections import deque


class ReconciliationAuditRecord:
    """Bounded audit record for reconciliation decisions."""

    __slots__ = ("timestamp", "node_id", "action", "reason", "queue_name", "task_count")

    def __init__(self, timestamp, node_id, action, reason, queue_name="default", task_count=0):
        self.timestamp = timestamp
        self.node_id = node_id
        self.action = action
        self.reason = reason
        self.queue_name = queue_name
        self.task_count = task_count

    def to_dict(self):
        return {
            "ts": round(self.timestamp, 3),
            "node": self.node_id,
            "action": self.action,
            "reason": self.reason,
            "queue": self.queue_name,
            "count": self.task_count,
        }


class ReconciliationScheduler:
    """Periodic reconciliation scheduler with startup stagger guard.

    When multiple nodes start at the same time they each schedule
    periodic reconciliation jobs. Without staggering, every node fires
    its reconciliation at the same wall-clock instant, which causes
    duplicate state scans, redundant queue scans, and thundering-herd
    load spikes on shared resources.

    The stagger guard computes a per-node jitter window derived from
    the node identity so that reconciliation is spread evenly across
    the base interval.  The guard also rejects stale or duplicate
    reconciliation triggers that arrive before the node's scheduled
    slot, and records bounded audit metadata for observability.
    """

    MAX_AUDIT_RECORDS = 256

    def __init__(
        self,
        node_id: str = "node-0",
        base_interval: float = 60.0,
        stagger_window: float = 30.0,
    ):
        self.node_id = node_id
        self.base_interval = base_interval
        self.stagger_window = min(stagger_window, base_interval * 0.5)

        # Derived jitter offset — deterministic per node_id so the same
        # node always lands in the same slot after a restart.
        digest = int(hashlib.sha256(node_id.encode()).hexdigest(), 16)
        self._jitter_offset = (digest % 1000) / 1000.0 * self.stagger_window

        self._startup_time: float = 0.0
        self._last_reconcile: Optional[float] = None
        self._reconcile_generation = 0
        self._started = False
        self._lock = threading.Lock()
        self._audit: deque = deque(maxlen=self.MAX_AUDIT_RECORDS)
        self._scheduler = TaskScheduler()

    # ---- stagger helpers ------------------------------------------------

    def _startup_deadline(self) -> float:
        """Earliest time this node may run its first reconcile after startup."""
        return self._startup_time + self._jitter_offset

    def _next_allowed(self, now: float) -> float:
        """Earliest wall-clock time the next reconcile is permitted."""
        if self._last_reconcile is None:
            # First reconcile: must wait for the startup jitter offset.
            return self._startup_deadline()
        # Subsequent reconciles: must wait at least base_interval since
        # the last accepted reconcile.
        return self._last_reconcile + self.base_interval

    def can_reconcile(self, now: Optional[float] = None) -> bool:
        """Check whether the node is inside its scheduled reconcile slot.

        Rejects stale (too early) and duplicate (same generation) triggers.
        """
        if now is None:
            now = time.time()

        with self._lock:
            if not self._started:
                # Node hasn't completed startup yet — defer.
                self._audit.append(
                    ReconciliationAuditRecord(
                        now, self.node_id, "deferred",
                        "startup_not_complete",
                    )
                )
                return False

            next_allowed = self._next_allowed(now)
            if now < next_allowed:
                self._audit.append(
                    ReconciliationAuditRecord(
                        now, self.node_id, "deferred",
                        f"before_stagger_next={round(next_allowed, 3)}",
                    )
                )
                return False

            return True

    def reconcile(self, queues_to_scan: Optional[list] = None, now: Optional[float] = None) -> dict:
        """Run a stagger-guarded reconciliation pass.

        Returns a dict with:
          - ``accepted`` (bool): whether the pass was allowed to run.
          - ``reason`` (str): human-readable explanation.
          - ``generation`` (int): monotonic generation counter.
          - ``scanned`` (list): queues that were reconciled.
        """
        if now is None:
            now = time.time()
        if queues_to_scan is None:
            queues_to_scan = ["default"]

        with self._lock:
            if not self._started:
                record = ReconciliationAuditRecord(
                    now, self.node_id, "rejected",
                    "startup_not_complete", task_count=0,
                )
                self._audit.append(record)
                return {
                    "accepted": False,
                    "reason": "node startup not complete",
                    "generation": self._reconcile_generation,
                    "scanned": [],
                }

            next_allowed = self._next_allowed(now)
            if now < next_allowed:
                record = ReconciliationAuditRecord(
                    now, self.node_id, "rejected",
                    f"before_stagger_next={round(next_allowed, 3)}",
                    task_count=0,
                )
                self._audit.append(record)
                return {
                    "accepted": False,
                    "reason": f"stagger guard: next allowed at {round(next_allowed, 3)}",
                    "generation": self._reconcile_generation,
                    "scanned": [],
                }

            # --- allowed: run reconciliation ---
            self._reconcile_generation += 1
            gen = self._reconcile_generation
            self._last_reconcile = now

            scanned = []
            total_tasks = 0
            for q in queues_to_scan:
                count = len(self._scheduler._queues.get(q, []))
                total_tasks += count
                scanned.append({"queue": q, "depth": count})

            record = ReconciliationAuditRecord(
                now, self.node_id, "reconciled",
                f"generation={gen}",
                queue_name=",".join(queues_to_scan),
                task_count=total_tasks,
            )
            self._audit.append(record)

            return {
                "accepted": True,
                "reason": "ok",
                "generation": gen,
                "scanned": scanned,
            }

    def mark_started(self) -> None:
        """Signal that the node has finished startup."""
        with self._lock:
            self._startup_time = time.time()
            self._started = True
            self._audit.append(
                ReconciliationAuditRecord(
                    self._startup_time, self.node_id, "started",
                    "node_startup_complete",
                )
            )

    def get_audit_log(self, limit: int = 50) -> list:
        """Return the last *limit* audit records (oldest first)."""
        with self._lock:
            records = list(self._audit)
            return [r.to_dict() for r in records[-limit:]]

    @property
    def generation(self) -> int:
        with self._lock:
            return self._reconcile_generation

    @property
    def last_reconcile(self) -> Optional[float]:
        with self._lock:
            return self._last_reconcile


# 2019-04-25T08:37:12 update

# 2019-06-04T16:40:00 update

# 2019-07-11T12:01:28 update

# 2019-08-02T12:20:21 update

# 2019-08-23T10:38:50 update

# 2019-10-31T13:55:52 update

# 2019-11-04T20:12:32 update

# 2019-12-13T12:22:36 update

# 2020-02-01T10:32:37 update

# 2020-02-26T09:44:38 update

# 2020-03-09T19:00:55 update

# 2020-05-01T18:40:34 update

# 2020-05-12T15:10:31 update

# 2020-06-30T13:24:19 update

# 2020-09-22T16:00:45 update

# 2020-10-20T10:52:48 update

# 2020-10-21T12:18:08 update

# 2020-11-06T12:35:01 update

# 2020-12-09T08:09:33 update

# 2021-01-07T08:20:36 update

# 2021-10-02T15:23:16 update

# 2021-10-06T16:14:57 update

# 2021-10-06T09:27:41 update

# 2021-11-19T08:37:40 update

# 2022-03-01T16:39:54 update

# 2022-05-26T13:43:07 update

# 2022-06-02T10:50:58 update

# 2022-06-14T10:46:48 update

# 2022-07-31T16:44:34 update

# 2022-08-30T18:20:12 update

# 2022-11-04T14:47:03 update

# 2022-12-06T10:36:49 update

# 2022-12-22T13:21:12 update

# 2022-12-26T12:24:50 update

# 2023-03-09T08:09:55 update

# 2023-05-01T10:07:37 update

# 2023-06-08T14:32:15 update

# 2023-07-14T17:24:18 update

# 2023-12-14T08:38:31 update

# 2024-02-20T13:43:58 update

# 2024-03-24T08:52:42 update

# 2024-03-28T15:27:17 update

# 2024-03-29T18:10:33 update

# 2024-04-15T20:18:31 update

# 2024-05-27T13:11:52 update

# 2024-05-27T16:42:56 update

# 2024-06-20T13:03:45 update

# 2024-06-28T12:32:58 update

# 2024-07-10T14:10:16 update

# 2024-07-26T14:18:59 update

# 2024-08-12T08:21:05 update

# 2024-08-21T16:58:40 update

# 2024-09-27T19:54:30 update

# 2024-10-21T13:47:42 update

# 2024-11-11T09:19:27 update

# 2024-12-24T08:23:41 update

# 2025-02-14T10:35:15 update

# 2025-03-31T18:09:40 update

# 2025-06-21T17:32:49 update

# 2025-07-21T16:52:28 update

# 2025-08-20T19:45:16 update

# 2025-11-04T18:54:24 update

# 2025-12-09T20:17:36 update

# 2026-01-12T15:42:32 update

# 2026-01-23T14:41:20 update

# 2026-03-18T14:43:07 update

# 2026-04-13T11:43:19 update
