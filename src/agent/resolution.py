"""Resolution Recorder — Pins handlers per attempt and guards against mid-run registry drift."""

import logging
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Set

from src.agent.registry import AgentRegistry, AgentStatus

logger = logging.getLogger(__name__)


class ResolutionPolicy(Enum):
    """Policy for how the recorder handles mid-run registry changes."""
    STRICT = "strict"       # Reject any change that affects pinned handlers
    DEFER = "defer"         # Queue changes until run completes
    INVALIDATE = "invalidate"  # Accept change, invalidate affected pins


@dataclass
class ResolutionEntry:
    """A single pinned resolution binding a task attempt to a handler."""
    task_id: str
    attempt: int
    agent_id: str
    agent_snapshot: Dict[str, Any]
    resolved_at: float = field(default_factory=time.time)
    invalidated: bool = False


class RegistryChangedError(Exception):
    """Raised when a mid-run registry update violates resolution policy."""
    def __init__(self, agent_id: str, change_type: str, policy: ResolutionPolicy):
        super().__init__(
            f"Registry change blocked: agent {agent_id} {change_type} "
            f"conflicts with pinned resolution (policy={policy.value})"
        )
        self.agent_id = agent_id
        self.change_type = change_type
        self.policy = policy


class ResolutionRecorder:
    """Tracks handler-to-attempt bindings and guards against mid-run registry drift.

    When a handler is resolved for a task attempt, the recorder pins it with a
    snapshot of the agent state. Any subsequent registry mutation that would
    affect a pinned handler is either rejected (STRICT), deferred (DEFER), or
    accepted with cache invalidation (INVALIDATE).
    """

    def __init__(
        self,
        registry: AgentRegistry,
        policy: ResolutionPolicy = ResolutionPolicy.STRICT,
    ):
        self._registry = registry
        self._policy = policy
        self._pins: Dict[str, ResolutionEntry] = {}  # key: "{task_id}::{attempt}"
        self._agent_pins: Dict[str, Set[str]] = {}    # agent_id -> set of pin keys
        self._deferred_changes: List[Dict[str, Any]] = []
        self._version = 0

    @property
    def policy(self) -> ResolutionPolicy:
        return self._policy

    def resolve(self, task_id: str, attempt: int, agent_id: str) -> ResolutionEntry:
        """Pin a handler for a given task attempt.

        Returns a ResolutionEntry with a snapshot of the agent state at
        resolution time.  Raises if the agent does not exist.
        """
        agent = self._registry.get(agent_id)
        if agent is None:
            raise ValueError(f"Agent {agent_id} not found in registry")

        key = f"{task_id}::{attempt}"
        if key in self._pins:
            existing = self._pins[key]
            if not existing.invalidated and existing.agent_id == agent_id:
                return existing

        snapshot = {
            "status": agent["status"],
            "type": agent["type"],
            "name": agent["name"],
            "version": agent.get("version", "1.0.0"),
        }
        entry = ResolutionEntry(
            task_id=task_id,
            attempt=attempt,
            agent_id=agent_id,
            agent_snapshot=snapshot,
        )
        self._pins[key] = entry
        self._agent_pins.setdefault(agent_id, set()).add(key)
        self._version += 1
        logger.info(
            "Pinned handler %s for task %s attempt %d",
            agent_id, task_id, attempt,
        )
        return entry

    def get(self, task_id: str, attempt: int) -> Optional[ResolutionEntry]:
        """Retrieve a pinned resolution, if any."""
        key = f"{task_id}::{attempt}"
        return self._pins.get(key)

    def validate_pin(self, task_id: str, attempt: int) -> bool:
        """Check whether a pinned handler is still valid against the live registry."""
        key = f"{task_id}::{attempt}"
        entry = self._pins.get(key)
        if entry is None or entry.invalidated:
            return False

        live = self._registry.get(entry.agent_id)
        if live is None:
            return False
        if live["status"] != entry.agent_snapshot["status"]:
            return False
        return True

    def check_before_registry_update(
        self, agent_id: str, change_type: str
    ) -> bool:
        """Guard to call before mutating the registry.

        Returns True if the change is allowed, False otherwise.
        Under STRICT policy, raises RegistryChangedError instead.
        """
        affected_keys = self._agent_pins.get(agent_id, set())
        active_pins = {k for k in affected_keys if k in self._pins and not self._pins[k].invalidated}

        if not active_pins:
            return True

        if self._policy == ResolutionPolicy.STRICT:
            raise RegistryChangedError(agent_id, change_type, self._policy)

        if self._policy == ResolutionPolicy.DEFER:
            self._deferred_changes.append({
                "agent_id": agent_id,
                "change_type": change_type,
                "at": time.time(),
            })
            logger.warning(
                "Deferring registry change for %s (%s), %d pins affected",
                agent_id, change_type, len(active_pins),
            )
            return False

        if self._policy == ResolutionPolicy.INVALIDATE:
            for key in active_pins:
                self._pins[key].invalidated = True
            self._agent_pins[agent_id] = set()
            self._version += 1
            logger.warning(
                "Invalidated %d pins for agent %s due to %s",
                len(active_pins), agent_id, change_type,
            )
            return True

        return True

    def release(self, task_id: str, attempt: int) -> bool:
        """Release a pin after a task attempt completes."""
        key = f"{task_id}::{attempt}"
        entry = self._pins.pop(key, None)
        if entry is None:
            return False
        agent_pins = self._agent_pins.get(entry.agent_id, set())
        agent_pins.discard(key)
        if not agent_pins:
            self._agent_pins.pop(entry.agent_id, None)
        return True

    def apply_deferred(self) -> List[Dict[str, Any]]:
        """Apply all deferred changes. Should be called after a run completes."""
        changes = list(self._deferred_changes)
        self._deferred_changes.clear()
        self._version += 1
        return changes

    @property
    def active_pin_count(self) -> int:
        return sum(1 for e in self._pins.values() if not e.invalidated)

    @property
    def version(self) -> int:
        return self._version
