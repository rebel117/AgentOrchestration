"""Regression tests for batch update validation guard (issue #73).

Covers: partial batch update success masking failures, input validation
before mutation, all-or-nothing semantics, and route-level edge cases.
"""

import pytest
from fastapi.testclient import TestClient

from src.agent import AgentRegistry, AgentStatus
from src.api.services import AgentConfigService, BatchUpdateError
from src.api.server import create_app


class TestBatchUpdateService:
    """Service-level tests for the batch update guard."""

    def setup_method(self):
        self.registry = AgentRegistry()
        self.service = AgentConfigService(self.registry)

    def test_empty_batch_rejected(self):
        with pytest.raises(BatchUpdateError) as exc_info:
            self.service.batch_update_status([])
        assert "cannot be empty" in str(exc_info.value)

    def test_batch_too_large_rejected(self):
        entries = [{"agent_id": f"fake-{i}", "status": "running"} for i in range(101)]
        with pytest.raises(BatchUpdateError) as exc_info:
            self.service.batch_update_status(entries)
        assert "too large" in str(exc_info.value).lower()

    def test_missing_agent_id_rejected(self):
        with pytest.raises(BatchUpdateError) as exc_info:
            self.service.batch_update_status([{"status": "running"}])
        assert "missing agent_id" in str(exc_info.value)

    def test_missing_status_rejected(self):
        agent_id = self.registry.register("test", "test")
        with pytest.raises(BatchUpdateError) as exc_info:
            self.service.batch_update_status([{"agent_id": agent_id}])
        assert "missing status" in str(exc_info.value)

    def test_invalid_status_rejected(self):
        agent_id = self.registry.register("test", "test")
        with pytest.raises(BatchUpdateError) as exc_info:
            self.service.batch_update_status([{"agent_id": agent_id, "status": "nonsense"}])
        assert "invalid status" in str(exc_info.value)

    def test_nonexistent_agent_rejected(self):
        with pytest.raises(BatchUpdateError) as exc_info:
            self.service.batch_update_status([{"agent_id": "no-such-agent", "status": "running"}])
        assert "not found" in str(exc_info.value)

    def test_invalid_transition_rejected(self):
        agent_id = self.registry.register("test", "test")
        # agent starts as PENDING, going straight to PAUSED is invalid
        with pytest.raises(BatchUpdateError) as exc_info:
            self.service.batch_update_status([{"agent_id": agent_id, "status": "paused"}])
        assert "Invalid transition" in str(exc_info.value)

    def test_valid_batch_succeeds(self):
        a1 = self.registry.register("agent-1", "test")
        a2 = self.registry.register("agent-2", "test")

        results = self.service.batch_update_status([
            {"agent_id": a1, "status": "running"},
            {"agent_id": a2, "status": "stopped"},
        ])
        assert len(results) == 2
        assert results[0]["status"] == "running"
        assert results[1]["status"] == "stopped"

    def test_partial_failure_rolls_back_all(self):
        """If one entry is invalid, nothing gets mutated."""
        a1 = self.registry.register("good-agent", "test")

        with pytest.raises(BatchUpdateError):
            self.service.batch_update_status([
                {"agent_id": a1, "status": "running"},
                {"agent_id": "nonexistent", "status": "running"},
            ])

        # a1 should NOT have been updated because the batch failed
        agent = self.registry.get(a1)
        assert agent["status"] == "pending"

    def test_double_start_rejected(self):
        agent_id = self.registry.register("test", "test")
        self.service.update_agent_status(agent_id, AgentStatus.RUNNING)

        with pytest.raises(BatchUpdateError):
            self.service.update_agent_status(agent_id, AgentStatus.RUNNING)

    def test_terminal_state_blocks_transition(self):
        agent_id = self.registry.register("test", "test")
        self.service.update_agent_status(agent_id, AgentStatus.RUNNING)
        self.service.update_agent_status(agent_id, AgentStatus.STOPPED)

        with pytest.raises(BatchUpdateError):
            self.service.update_agent_status(agent_id, AgentStatus.RUNNING)


class TestBatchUpdateRoute:
    """Route-level tests using FastAPI test client."""

    def setup_method(self):
        self.app = create_app()
        self.client = TestClient(self.app)
        # Access the service used by the routes
        from src.api import routes as r
        self._orig_service = r.service
        self._registry = r.service.registry
        self._auth_headers = {"Authorization": "Bearer test-token"}

    def teardown_method(self):
        from src.api import routes as r
        r.service = self._orig_service

    def _register_test_agent(self, name="test-agent"):
        return self._registry.register(name, "test-type")

    def test_batch_endpoint_success(self):
        a1 = self._register_test_agent("alpha")
        a2 = self._register_test_agent("beta")

        resp = self.client.post("/api/v2/agents/batch/status", json=[
            {"agent_id": a1, "status": "running"},
            {"agent_id": a2, "status": "stopped"},
        ], headers=self._auth_headers)
        assert resp.status_code == 200
        data = resp.json()
        assert data["count"] == 2

    def test_batch_endpoint_validation_error(self):
        resp = self.client.post("/api/v2/agents/batch/status", json=[
            {"agent_id": "", "status": "running"},
        ], headers=self._auth_headers)
        assert resp.status_code == 400

    def test_batch_endpoint_empty_body(self):
        resp = self.client.post("/api/v2/agents/batch/status", json=[], headers=self._auth_headers)
        assert resp.status_code == 400

    def test_start_agent_valid(self):
        aid = self._register_test_agent()
        resp = self.client.post(f"/api/v2/agents/{aid}/start", headers=self._auth_headers)
        assert resp.status_code == 200

    def test_start_nonexistent_agent(self):
        resp = self.client.post("/api/v2/agents/no-such-id/start", headers=self._auth_headers)
        assert resp.status_code == 409

    def test_register_empty_name(self):
        resp = self.client.post("/api/v2/agents?name=&agent_type=test", headers=self._auth_headers)
        assert resp.status_code == 400
