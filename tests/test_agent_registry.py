import pytest
from src.agent.registry import (
    AgentRegistry,
    AgentStatus,
    HandlerValidationError,
)


class TestHandlerNameValidation:
    """Tests for path traversal prevention in handler names."""

    def setup_method(self):
        self.registry = AgentRegistry()

    # --- Valid names should still work ---

    def test_valid_simple_name(self):
        agent_id = self.registry.register("my-handler", "worker.processor")
        assert agent_id is not None

    def test_valid_alphanumeric_name(self):
        agent_id = self.registry.register("handler123", "worker.processor")
        assert agent_id is not None

    def test_valid_dotted_name(self):
        agent_id = self.registry.register("my.handler", "worker.processor")
        assert agent_id is not None

    def test_valid_dashed_name(self):
        agent_id = self.registry.register("my-handler-v2", "worker.processor")
        assert agent_id is not None

    def test_valid_underscored_name(self):
        agent_id = self.registry.register("my_handler", "worker.processor")
        assert agent_id is not None

    # --- Path traversal via .. should be rejected ---

    def test_reject_dotdot_in_name(self):
        with pytest.raises(HandlerValidationError, match="invalid path characters"):
            self.registry.register("../etc/passwd", "worker.processor")

    def test_reject_dotdot_in_type(self):
        with pytest.raises(HandlerValidationError, match="invalid path characters"):
            self.registry.register("good-name", "../evil.type")

    def test_reject_dotdot_prefix_name(self):
        with pytest.raises(HandlerValidationError):
            self.registry.register("..", "worker.processor")

    def test_reject_dotdot_suffix_name(self):
        with pytest.raises(HandlerValidationError):
            self.registry.register("handler/..", "worker.processor")

    # --- Forward slash should be rejected ---

    def test_reject_slash_in_name(self):
        with pytest.raises(HandlerValidationError, match="invalid path characters"):
            self.registry.register("path/to/handler", "worker.processor")

    def test_reject_slash_in_type(self):
        with pytest.raises(HandlerValidationError, match="invalid path characters"):
            self.registry.register("handler", "path/to/type")

    # --- Backslash should be rejected ---

    def test_reject_backslash_in_name(self):
        with pytest.raises(HandlerValidationError, match="invalid path characters"):
            self.registry.register("path\\to\\handler", "worker.processor")

    def test_reject_backslash_in_type(self):
        with pytest.raises(HandlerValidationError, match="invalid path characters"):
            self.registry.register("handler", "path\\to\\type")

    # --- Null bytes should be rejected ---

    def test_reject_null_byte_in_name(self):
        with pytest.raises(HandlerValidationError, match="invalid path characters"):
            self.registry.register("handler\x00.txt", "worker.processor")

    def test_reject_null_byte_in_type(self):
        with pytest.raises(HandlerValidationError, match="invalid path characters"):
            self.registry.register("handler", "worker\x00.evil")

    # --- Empty / non-string names ---

    def test_reject_empty_name(self):
        with pytest.raises(HandlerValidationError, match="non-empty string"):
            self.registry.register("", "worker.processor")

    def test_reject_empty_type(self):
        with pytest.raises(HandlerValidationError, match="non-empty string"):
            self.registry.register("handler", "")

    def test_reject_non_string_name(self):
        with pytest.raises(HandlerValidationError):
            self.registry.register(123, "worker.processor")

    # --- Names with special shell characters ---

    def test_reject_semicolon_in_name(self):
        with pytest.raises(HandlerValidationError):
            self.registry.register("handler;rm", "worker.processor")

    def test_reject_pipe_in_name(self):
        with pytest.raises(HandlerValidationError):
            self.registry.register("handler|cmd", "worker.processor")

    def test_reject_dollar_in_name(self):
        with pytest.raises(HandlerValidationError):
            self.registry.register("$HOME", "worker.processor")

    # --- Artifact path building ---

    def test_artifact_path_is_set(self):
        agent_id = self.registry.register("my-handler", "worker.processor")
        agent = self.registry.get(agent_id)
        assert agent["artifact_path"] is not None
        assert "plugins" in agent["artifact_path"]
        assert "my-handler" in agent["artifact_path"]

    def test_artifact_path_stays_in_plugins_dir(self):
        agent_id = self.registry.register("safe-handler", "worker.processor")
        agent = self.registry.get(agent_id)
        path = agent["artifact_path"]
        assert not path.startswith("/")
        assert ".." not in path

    # --- Cache invalidation ---

    def test_cache_cleared_on_delete(self):
        agent_id = self.registry.register("cached-handler", "worker.processor")
        cache_key = "worker.processor:cached-handler"
        assert cache_key in self.registry._handler_cache
        self.registry.delete(agent_id)
        assert cache_key not in self.registry._handler_cache

    def test_cache_invalidated_for_handler(self):
        agent_id = self.registry.register("temp-handler", "worker.processor")
        self.registry._invalidate_cache("temp-handler")
        cache_key = "worker.processor:temp-handler"
        assert cache_key not in self.registry._handler_cache


class TestAgentRegistryBasic:
    """Existing basic registry tests, verified still pass."""

    def setup_method(self):
        self.registry = AgentRegistry()

    def test_register_agent(self):
        agent_id = self.registry.register("test-agent", "worker.processor")
        assert agent_id is not None
        assert self.registry.count() == 1

    def test_get_agent(self):
        agent_id = self.registry.register("test-agent", "worker.processor")
        agent = self.registry.get(agent_id)
        assert agent is not None
        assert agent["name"] == "test-agent"
        assert agent["type"] == "worker.processor"

    def test_get_nonexistent_agent(self):
        agent = self.registry.get("nonexistent-id")
        assert agent is None

    def test_list_agents(self):
        self.registry.register("agent-1", "worker.processor")
        self.registry.register("agent-2", "worker.analyzer")
        self.registry.register("agent-3", "monitor.watcher")
        assert len(self.registry.list()) == 3

    def test_list_agents_by_group(self):
        self.registry.register("agent-1", "worker.processor")
        self.registry.register("agent-2", "monitor.watcher")
        workers = self.registry.list(group="worker")
        assert len(workers) == 1

    def test_update_status(self):
        agent_id = self.registry.register("test-agent", "worker.processor")
        assert self.registry.update_status(agent_id, AgentStatus.RUNNING)
        agent = self.registry.get(agent_id)
        assert agent["status"] == "running"

    def test_delete_agent(self):
        agent_id = self.registry.register("test-agent", "worker.processor")
        assert self.registry.delete(agent_id)
        assert self.registry.count() == 0

    def test_delete_nonexistent_agent(self):
        assert not self.registry.delete("nonexistent-id")

# 2019-01-23T10:28:57 update

# 2019-01-28T18:15:57 update

# 2019-02-22T11:46:37 update

# 2019-03-27T14:43:52 update

# 2019-04-12T16:58:25 update

# 2019-05-27T15:15:28 update

# 2019-07-17T14:36:58 update

# 2019-09-06T12:29:31 update

# 2019-11-27T17:33:26 update

# 2019-11-28T08:42:43 update

# 2019-12-03T20:34:02 update

# 2019-12-26T08:15:09 update

# 2020-01-07T09:36:32 update

# 2020-01-10T12:44:52 update

# 2020-07-05T19:33:32 update

# 2020-07-07T14:16:11 update

# 2020-07-28T08:29:39 update

# 2020-08-26T18:58:26 update

# 2020-08-28T09:50:37 update

# 2020-09-17T15:23:33 update

# 2020-09-23T16:22:24 update

# 2020-10-14T13:27:24 update

# 2020-11-20T11:40:04 update

# 2020-12-10T13:55:01 update

# 2020-12-25T20:33:02 update

# 2021-03-22T19:33:48 update

# 2021-03-26T15:22:19 update

# 2021-07-16T20:24:40 update

# 2021-07-22T13:19:23 update

# 2021-08-16T19:16:26 update

# 2021-10-02T13:32:20 update

# 2021-10-23T18:31:31 update

# 2021-10-29T13:55:10 update

# 2022-07-31T17:35:39 update

# 2022-09-27T09:32:34 update

# 2022-11-07T14:44:52 update

# 2023-01-23T14:07:09 update

# 2023-03-16T15:23:15 update

# 2023-07-03T18:33:44 update

# 2023-07-27T09:37:15 update

# 2023-11-16T11:22:59 update

# 2023-12-20T14:25:29 update

# 2024-03-07T17:37:47 update

# 2024-04-10T10:40:42 update

# 2024-06-19T19:57:49 update

# 2024-12-05T18:02:46 update

# 2025-01-15T16:13:24 update

# 2025-03-12T20:58:57 update

# 2025-06-24T20:33:23 update

# 2025-08-25T10:56:35 update

# 2025-09-12T17:51:52 update

# 2025-10-06T20:01:10 update

# 2025-10-14T11:48:40 update

# 2026-01-29T13:09:29 update
