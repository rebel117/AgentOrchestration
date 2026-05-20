import pytest
import time
from unittest.mock import MagicMock

from src.agent.registry import AgentRegistry, AgentStatus
from src.agent.resolution import (
    ResolutionRecorder,
    ResolutionPolicy,
    ResolutionEntry,
    RegistryChangedError,
)


class TestResolutionRecorderBasic:
    """Core pin/unpin and lookup behaviour."""

    def setup_method(self):
        self.registry = AgentRegistry()
        self.agent_id = self.registry.register("handler-1", "worker.processor")
        self.recorder = ResolutionRecorder(self.registry)

    def test_resolve_creates_pin(self):
        entry = self.recorder.resolve("task-1", 1, self.agent_id)
        assert entry.task_id == "task-1"
        assert entry.attempt == 1
        assert entry.agent_id == self.agent_id
        assert not entry.invalidated

    def test_resolve_snapshots_agent_state(self):
        entry = self.recorder.resolve("task-1", 1, self.agent_id)
        assert entry.agent_snapshot["status"] == "pending"
        assert entry.agent_snapshot["type"] == "worker.processor"

    def test_resolve_nonexistent_agent_raises(self):
        with pytest.raises(ValueError, match="not found"):
            self.recorder.resolve("task-1", 1, "ghost-agent")

    def test_get_returns_pinned_entry(self):
        self.recorder.resolve("task-1", 1, self.agent_id)
        entry = self.recorder.get("task-1", 1)
        assert entry is not None
        assert entry.agent_id == self.agent_id

    def test_get_unknown_returns_none(self):
        assert self.recorder.get("task-1", 99) is None

    def test_resolve_same_task_same_agent_is_idempotent(self):
        e1 = self.recorder.resolve("task-1", 1, self.agent_id)
        e2 = self.recorder.resolve("task-1", 1, self.agent_id)
        assert e1 is e2

    def test_multiple_tasks_pin_same_handler(self):
        self.recorder.resolve("task-1", 1, self.agent_id)
        self.recorder.resolve("task-2", 1, self.agent_id)
        assert self.recorder.active_pin_count == 2

    def test_release_removes_pin(self):
        self.recorder.resolve("task-1", 1, self.agent_id)
        assert self.recorder.release("task-1", 1) is True
        assert self.recorder.get("task-1", 1) is None
        assert self.recorder.active_pin_count == 0

    def test_release_unknown_returns_false(self):
        assert self.recorder.release("task-1", 1) is False


class TestValidatePin:
    """Pin validation against live registry state."""

    def setup_method(self):
        self.registry = AgentRegistry()
        self.agent_id = self.registry.register("handler-1", "worker.processor")
        self.recorder = ResolutionRecorder(self.registry)

    def test_valid_pin_returns_true(self):
        self.recorder.resolve("task-1", 1, self.agent_id)
        assert self.recorder.validate_pin("task-1", 1) is True

    def test_pin_invalidated_by_status_change(self):
        self.recorder.resolve("task-1", 1, self.agent_id)
        self.registry.update_status(self.agent_id, AgentStatus.STOPPED)
        assert self.recorder.validate_pin("task-1", 1) is False

    def test_pin_invalidated_by_agent_deletion(self):
        self.recorder.resolve("task-1", 1, self.agent_id)
        self.registry.delete(self.agent_id)
        assert self.recorder.validate_pin("task-1", 1) is False

    def test_no_pin_returns_false(self):
        assert self.recorder.validate_pin("task-1", 1) is False


class TestStrictPolicy:
    """STRICT policy: mid-run registry changes raise."""

    def setup_method(self):
        self.registry = AgentRegistry()
        self.agent_id = self.registry.register("handler-1", "worker.processor")
        self.recorder = ResolutionRecorder(self.registry, ResolutionPolicy.STRICT)

    def test_no_pin_allows_update(self):
        assert self.recorder.check_before_registry_update(self.agent_id, "status_change") is True

    def test_active_pin_blocks_update(self):
        self.recorder.resolve("task-1", 1, self.agent_id)
        with pytest.raises(RegistryChangedError):
            self.recorder.check_before_registry_update(self.agent_id, "status_change")

    def test_released_pin_allows_update(self):
        self.recorder.resolve("task-1", 1, self.agent_id)
        self.recorder.release("task-1", 1)
        assert self.recorder.check_before_registry_update(self.agent_id, "status_change") is True


class TestDeferPolicy:
    """DEFER policy: changes queue until run completes."""

    def setup_method(self):
        self.registry = AgentRegistry()
        self.agent_id = self.registry.register("handler-1", "worker.processor")
        self.recorder = ResolutionRecorder(self.registry, ResolutionPolicy.DEFER)

    def test_active_pin_defers_update(self):
        self.recorder.resolve("task-1", 1, self.agent_id)
        result = self.recorder.check_before_registry_update(self.agent_id, "status_change")
        assert result is False

    def test_deferred_changes_stored(self):
        self.recorder.resolve("task-1", 1, self.agent_id)
        self.recorder.check_before_registry_update(self.agent_id, "status_change")
        deferred = self.recorder.apply_deferred()
        assert len(deferred) == 1
        assert deferred[0]["agent_id"] == self.agent_id
        assert deferred[0]["change_type"] == "status_change"

    def test_apply_deferred_clears_queue(self):
        self.recorder.resolve("task-1", 1, self.agent_id)
        self.recorder.check_before_registry_update(self.agent_id, "status_change")
        self.recorder.apply_deferred()
        assert self.recorder.apply_deferred() == []


class TestInvalidatePolicy:
    """INVALIDATE policy: accept change, invalidate affected pins."""

    def setup_method(self):
        self.registry = AgentRegistry()
        self.agent_id = self.registry.register("handler-1", "worker.processor")
        self.recorder = ResolutionRecorder(self.registry, ResolutionPolicy.INVALIDATE)

    def test_active_pin_is_invalidated(self):
        self.recorder.resolve("task-1", 1, self.agent_id)
        result = self.recorder.check_before_registry_update(self.agent_id, "delete")
        assert result is True
        entry = self.recorder.get("task-1", 1)
        assert entry.invalidated is True

    def test_invalidate_reduces_active_count(self):
        self.recorder.resolve("task-1", 1, self.agent_id)
        self.recorder.resolve("task-2", 1, self.agent_id)
        assert self.recorder.active_pin_count == 2
        self.recorder.check_before_registry_update(self.agent_id, "delete")
        assert self.recorder.active_pin_count == 0

    def test_invalidated_pin_fails_validation(self):
        self.recorder.resolve("task-1", 1, self.agent_id)
        self.recorder.check_before_registry_update(self.agent_id, "delete")
        assert self.recorder.validate_pin("task-1", 1) is False


class TestVersionTracking:
    """Version increments on state changes."""

    def setup_method(self):
        self.registry = AgentRegistry()
        self.agent_id = self.registry.register("handler-1", "worker.processor")
        self.recorder = ResolutionRecorder(self.registry, ResolutionPolicy.INVALIDATE)

    def test_version_bumps_on_resolve(self):
        v0 = self.recorder.version
        self.recorder.resolve("task-1", 1, self.agent_id)
        assert self.recorder.version > v0

    def test_version_bumps_on_invalidate(self):
        self.recorder.resolve("task-1", 1, self.agent_id)
        v1 = self.recorder.version
        self.recorder.check_before_registry_update(self.agent_id, "delete")
        assert self.recorder.version > v1

    def test_version_bumps_on_apply_deferred(self):
        recorder = ResolutionRecorder(self.registry, ResolutionPolicy.DEFER)
        recorder.resolve("task-1", 1, self.agent_id)
        recorder.check_before_registry_update(self.agent_id, "change")
        v1 = recorder.version
        recorder.apply_deferred()
        assert recorder.version > v1
