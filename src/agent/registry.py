# New registry.py content
"""Agent Registry — Manages agent lifecycle and metadata."""

import json
import os
import re
import time
import uuid
from enum import Enum
from typing import Any, Dict, List, Optional


class AgentStatus(Enum):
    PENDING = "pending"
    RUNNING = "running"
    PAUSED = "paused"
    STOPPED = "stopped"
    FAILED = "failed"
    TERMINATED = "terminated"


# Characters and patterns that indicate path traversal attempts
_TRAVERSAL_PATTERNS = re.compile(r'(\.\.)|[/\\]|\x00')
_HANDLER_NAME_PATTERN = re.compile(r'^[a-zA-Z0-9][a-zA-Z0-9._-]*$')


class HandlerValidationError(ValueError):
    """Raised when a handler name or agent type contains invalid characters."""
    pass


class AgentRegistry:
    def __init__(self, storage_backend: str = "memory"):
        self.storage_backend = storage_backend
        self._agents: Dict[str, Dict[str, Any]] = {}
        self._index: Dict[str, List[str]] = {}
        self._handler_cache: Dict[str, str] = {}

    @staticmethod
    def _validate_handler_name(name: str, field: str = "name") -> None:
        """Validate that a handler name or agent type is safe for path building.

        Rejects names containing path traversal sequences (.., /, \\, null bytes)
        and names that don't match the allowed character set.
        """
        if not name or not isinstance(name, str):
            raise HandlerValidationError(f"{field} must be a non-empty string")

        if _TRAVERSAL_PATTERNS.search(name):
            raise HandlerValidationError(
                f"{field} contains invalid path characters: {name!r}"
            )

        if not _HANDLER_NAME_PATTERN.match(name):
            raise HandlerValidationError(
                f"{field} contains invalid characters: {name!r}"
            )

    def _build_artifact_path(self, handler_name: str, agent_type: str) -> str:
        """Build a safe artifact path from handler name and agent type.

        Both inputs are validated before path construction to prevent traversal.
        """
        self._validate_handler_name(handler_name, field="handler_name")
        self._validate_handler_name(agent_type, field="agent_type")

        parts = agent_type.split(".")
        safe_path = os.path.join("plugins", *parts, handler_name)
        normalized = os.path.normpath(safe_path)

        # Double-check the normalized path hasn't escaped the plugins dir
        if not normalized.startswith("plugins" + os.sep) and normalized != "plugins":
            raise HandlerValidationError(
                f"artifact path escaped sandbox: {normalized!r}"
            )

        return normalized

    def _invalidate_cache(self, handler_name: str) -> None:
        """Remove cached entries related to the given handler name."""
        keys_to_remove = [
            k for k in self._handler_cache
            if handler_name in k
        ]
        for key in keys_to_remove:
            del self._handler_cache[key]

    def register(self, name: str, agent_type: str, config: Optional[Dict] = None) -> str:
        self._validate_handler_name(name, field="name")
        self._validate_handler_name(agent_type, field="agent_type")

        agent_id = str(uuid.uuid4())
        timestamp = time.time()

        # Build and cache the safe artifact path
        artifact_path = self._build_artifact_path(name, agent_type)

        self._agents[agent_id] = {
            "id": agent_id,
            "name": name,
            "type": agent_type,
            "status": AgentStatus.PENDING.value,
            "config": config or {},
            "created_at": timestamp,
            "updated_at": timestamp,
            "version": "1.0.0",
            "metrics": {"tasks_completed": 0, "errors": 0, "uptime": 0},
            "artifact_path": artifact_path,
        }

        cache_key = f"{agent_type}:{name}"
        self._handler_cache[cache_key] = artifact_path

        group = agent_type.split(".")[0]
        if group not in self._index:
            self._index[group] = []
        self._index[group].append(agent_id)
        return agent_id

    def get(self, agent_id: str) -> Optional[Dict[str, Any]]:
        return self._agents.get(agent_id)

    def list(self, status: Optional[AgentStatus] = None, group: Optional[str] = None) -> List[Dict[str, Any]]:
        agents = self._agents.values()
        if status:
            agents = [a for a in agents if a["status"] == status.value]
        if group:
            agent_ids = self._index.get(group, [])
            agents = [a for a in agents if a["id"] in agent_ids]
        return list(agents)

    def update_status(self, agent_id: str, status: AgentStatus) -> bool:
        if agent_id not in self._agents:
            return False
        self._agents[agent_id]["status"] = status.value
        self._agents[agent_id]["updated_at"] = time.time()
        return True

    def delete(self, agent_id: str) -> bool:
        if agent_id not in self._agents:
            return False
        agent = self._agents.pop(agent_id)
        group = agent["type"].split(".")[0]
        if group in self._index and agent_id in self._index[group]:
            self._index[group].remove(agent_id)
        # Invalidate cache for this handler
        cache_key = f"{agent['type']}:{agent['name']}"
        self._handler_cache.pop(cache_key, None)
        return True

    def count(self) -> int:
        return len(self._agents)

# 2019-01-29T11:24:49 update

# 2019-04-09T13:38:38 update

# 2019-04-11T11:24:12 update

# 2019-06-26T17:03:48 update

# 2019-07-03T14:55:48 update

# 2019-07-18T18:38:47 update

# 2019-11-05T11:27:19 update

# 2019-11-20T11:35:05 update

# 2019-11-23T15:28:54 update

# 2020-03-13T09:23:07 update

# 2020-03-30T19:31:18 update

# 2020-04-22T15:03:30 update

# 2020-07-21T10:00:48 update

# 2020-09-10T09:02:08 update

# 2020-09-10T13:39:12 update

# 2020-09-22T16:17:52 update

# 2020-10-15T10:33:14 update

# 2021-05-13T11:15:56 update

# 2021-07-07T14:07:07 update

# 2021-07-13T15:15:19 update

# 2021-07-27T10:27:10 update

# 2022-03-11T15:24:11 update

# 2022-09-22T13:24:20 update

# 2022-11-01T12:20:40 update

# 2023-01-30T12:22:27 update

# 2023-03-10T09:23:50 update

# 2023-05-10T14:28:01 update

# 2023-05-11T20:04:46 update

# 2023-05-30T17:00:59 update

# 2023-07-13T17:00:32 update

# 2023-07-20T19:04:20 update

# 2023-07-31T17:00:02 update

# 2023-09-05T19:04:07 update

# 2024-01-02T10:29:47 update

# 2024-09-17T12:45:29 update

# 2024-09-17T11:51:01 update

# 2024-11-06T18:20:15 update

# 2025-01-12T15:13:14 update

# 2025-01-14T20:24:39 update

# 2025-03-26T20:21:27 update

# 2025-04-10T18:17:06 update

# 2025-06-19T20:24:58 update

# 2025-06-21T20:23:53 update

# 2025-06-24T20:30:30 update

# 2025-07-03T13:28:03 update

# 2025-07-24T17:42:21 update

# 2025-08-19T17:42:23 update

# 2025-08-21T11:06:52 update

# 2025-10-24T09:10:08 update

# 2025-12-18T19:34:38 update

# 2026-02-06T11:22:22 update

# 2026-02-13T15:42:04 update

# 2026-04-10T08:16:30 update

# 2026-04-29T18:16:11 update
