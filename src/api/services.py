"""Service layer for agent config API.

Centralizes validation so it happens before any lookup or mutation,
preventing partial batch update success from masking failures.
"""

from typing import Any, Dict, List, Optional

from src.agent import AgentRegistry, AgentStatus
from src.common.errors import AgentOrchestratorError


class BatchUpdateError(AgentOrchestratorError):
    """Raised when a batch update contains invalid entries."""
    def __init__(self, errors: List[str]):
        self.errors = errors
        super().__init__(f"Batch update rejected: {'; '.join(errors)}")


class AgentConfigService:
    """Shared service for agent config operations.

    All validation happens here, before the registry is touched.
    Batch updates are all-or-nothing: if any entry fails validation,
    the entire batch is rejected.
    """

    def __init__(self, registry: Optional[AgentRegistry] = None):
        self.registry = registry or AgentRegistry()

    def _validate_agent_exists(self, agent_id: str) -> Dict[str, Any]:
        agent = self.registry.get(agent_id)
        if not agent:
            raise BatchUpdateError([f"Agent not found: {agent_id}"])
        return agent

    def _validate_status_transition(self, agent_id: str, target: AgentStatus) -> None:
        agent = self._validate_agent_exists(agent_id)
        current = AgentStatus(agent["status"])

        # Enforce valid lifecycle transitions
        valid_transitions = {
            AgentStatus.PENDING: {AgentStatus.RUNNING, AgentStatus.STOPPED},
            AgentStatus.RUNNING: {AgentStatus.PAUSED, AgentStatus.STOPPED, AgentStatus.FAILED},
            AgentStatus.PAUSED: {AgentStatus.RUNNING, AgentStatus.STOPPED},
            AgentStatus.FAILED: {AgentStatus.PENDING, AgentStatus.STOPPED},
            AgentStatus.STOPPED: set(),  # terminal
            AgentStatus.TERMINATED: set(),  # terminal
        }

        allowed = valid_transitions.get(current, set())
        if target not in allowed:
            raise BatchUpdateError([
                f"Invalid transition for agent {agent_id}: "
                f"{current.value} -> {target.value}"
            ])

    def _validate_name(self, name: str) -> None:
        if not name or not name.strip():
            raise BatchUpdateError(["Agent name cannot be empty"])
        if len(name) > 128:
            raise BatchUpdateError([f"Agent name too long: {len(name)} chars (max 128)"])

    def _validate_agent_type(self, agent_type: str) -> None:
        if not agent_type or not agent_type.strip():
            raise BatchUpdateError(["Agent type cannot be empty"])
        if len(agent_type) > 64:
            raise BatchUpdateError([f"Agent type too long: {len(agent_type)} chars (max 64)"])

    def register_agent(self, name: str, agent_type: str,
                       config: Optional[Dict] = None) -> str:
        self._validate_name(name)
        self._validate_agent_type(agent_type)
        return self.registry.register(name, agent_type, config)

    def update_agent_status(self, agent_id: str, target: AgentStatus) -> bool:
        self._validate_status_transition(agent_id, target)
        return self.registry.update_status(agent_id, target)

    def batch_update_status(self, updates: List[Dict[str, str]]) -> List[Dict[str, Any]]:
        """Batch status update — all-or-nothing.

        Each entry: {"agent_id": "...", "status": "running"}

        Validation for ALL entries runs before any mutation.
        """
        if not updates:
            raise BatchUpdateError(["Batch update cannot be empty"])

        if len(updates) > 100:
            raise BatchUpdateError([f"Batch too large: {len(updates)} entries (max 100)"])

        # Phase 1: Validate everything first (no mutations)
        parsed = []
        validation_errors = []
        for i, entry in enumerate(updates):
            agent_id = entry.get("agent_id", "")
            status_str = entry.get("status", "")

            if not agent_id:
                validation_errors.append(f"Entry {i}: missing agent_id")
                continue
            if not status_str:
                validation_errors.append(f"Entry {i}: missing status")
                continue

            try:
                target = AgentStatus(status_str)
            except ValueError:
                validation_errors.append(
                    f"Entry {i}: invalid status '{status_str}'"
                )
                continue

            # Check agent exists and transition is valid
            try:
                self._validate_status_transition(agent_id, target)
            except BatchUpdateError as e:
                validation_errors.extend(e.errors)

            parsed.append((agent_id, target))

        if validation_errors:
            raise BatchUpdateError(validation_errors)

        # Phase 2: All validated, now mutate
        results = []
        for agent_id, target in parsed:
            self.registry.update_status(agent_id, target)
            results.append({
                "agent_id": agent_id,
                "status": target.value,
                "updated": True,
            })

        return results

    def get_agent(self, agent_id: str) -> Optional[Dict]:
        return self.registry.get(agent_id)

    def list_agents(self, status: Optional[AgentStatus] = None,
                    group: Optional[str] = None) -> List[Dict]:
        return self.registry.list(status=status, group=group)

    def delete_agent(self, agent_id: str) -> bool:
        self._validate_agent_exists(agent_id)
        return self.registry.delete(agent_id)

    def count_agents(self) -> int:
        return self.registry.count()
