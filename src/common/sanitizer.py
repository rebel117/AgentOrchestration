"""Exception context sanitizer — strips raw payloads from error tracking."""

import re
from typing import Any, Dict, List, Optional, Set

# Fields that carry raw task/user data and must not appear in exception context.
BLOCKED_FIELDS: Set[str] = {
    "payload", "input", "body", "data", "raw", "content",
    "args", "kwargs", "params", "request_body", "response_body",
    "headers", "token", "password", "secret", "credentials",
    "user_data", "task_data", "task_input",
}

# Fields that are safe to include in exception context for debugging.
ALLOWED_FIELDS: Set[str] = {
    "task_id", "agent_id", "execution_id", "error_class", "error_type",
    "error_message", "duration", "timestamp", "status", "state",
    "retry_count", "attempt", "step", "stage", "run_id", "job_id",
}


def sanitize_context(context: Dict[str, Any]) -> Dict[str, Any]:
    """Remove raw payload fields from exception context.

    Keeps only approved safe fields (task_id, error_class, etc.) and
    drops anything that might contain raw user data.
    """
    sanitized = {}
    for key, value in context.items():
        key_lower = key.lower()
        if key_lower in ALLOWED_FIELDS:
            sanitized[key] = value
        elif key_lower in BLOCKED_FIELDS:
            sanitized[key] = "<redacted>"
        elif _is_nested_container(value):
            sanitized[key] = sanitize_value(value)
        else:
            sanitized[key] = value
    return sanitized


def sanitize_value(value: Any, depth: int = 0) -> Any:
    """Recursively sanitize nested structures, blocking raw payloads."""
    if depth > 5:
        return "<truncated>"
    if isinstance(value, dict):
        return sanitize_context(value)
    if isinstance(value, (list, tuple)):
        return [sanitize_value(item, depth + 1) for item in value]
    if isinstance(value, str):
        return _redact_secrets(value)
    return value


def _is_nested_container(value: Any) -> bool:
    return isinstance(value, (dict, list, tuple))


_SENSITIVE_PATTERNS = [
    re.compile(r"(api[_-]?key\s*[:=]\s*)\S+", re.IGNORECASE),
    re.compile(r"(token\s*[:=]\s*)\S+", re.IGNORECASE),
    re.compile(r"(password\s*[:=]\s*)\S+", re.IGNORECASE),
    re.compile(r"(secret\s*[:=]\s*)\S+", re.IGNORECASE),
    re.compile(r"(bearer\s+)\S+", re.IGNORECASE),
]


def _redact_secrets(text: str) -> str:
    """Redact common secret patterns from strings."""
    for pattern in _SENSITIVE_PATTERNS:
        text = pattern.sub(r"\1<redacted>", text)
    return text


def build_safe_error_context(
    task_id: Optional[str] = None,
    agent_id: Optional[str] = None,
    error: Optional[Exception] = None,
    **extra: Any,
) -> Dict[str, Any]:
    """Build a sanitized exception context dict for error tracking.

    This is the recommended entry point for constructing error context
    that will be sent to monitoring / error tracking integrations.
    """
    context: Dict[str, Any] = {}
    if task_id is not None:
        context["task_id"] = task_id
    if agent_id is not None:
        context["agent_id"] = agent_id
    if error is not None:
        context["error_class"] = type(error).__name__
        context["error_message"] = str(error)[:500]
    context.update(extra)
    return sanitize_context(context)
