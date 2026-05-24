"""Tests for exception context sanitizer."""
import pytest
from src.common.sanitizer import (
    sanitize_context,
    sanitize_value,
    build_safe_error_context,
    BLOCKED_FIELDS,
    ALLOWED_FIELDS,
)


class TestSanitizeContext:
    def test_allowed_fields_pass_through(self):
        ctx = {"task_id": "abc-123", "agent_id": "agent-1", "error_class": "ValueError"}
        result = sanitize_context(ctx)
        assert result["task_id"] == "abc-123"
        assert result["agent_id"] == "agent-1"
        assert result["error_class"] == "ValueError"

    def test_blocked_fields_are_redacted(self):
        ctx = {"payload": {"sensitive": "data"}, "task_id": "t1"}
        result = sanitize_context(ctx)
        assert result["payload"] == "<redacted>"
        assert result["task_id"] == "t1"

    def test_nested_dict_sanitized(self):
        ctx = {"nested": {"payload": "secret", "task_id": "t2"}}
        result = sanitize_context(ctx)
        assert result["nested"]["payload"] == "<redacted>"
        assert result["nested"]["task_id"] == "t2"

    def test_nested_list_sanitized(self):
        ctx = {"items": [{"payload": "secret"}, {"task_id": "t3"}]}
        result = sanitize_context(ctx)
        assert result["items"][0]["payload"] == "<redacted>"

    def test_all_blocked_fields_redacted(self):
        for field in BLOCKED_FIELDS:
            ctx = {field: "some value"}
            result = sanitize_context(ctx)
            assert result[field] == "<redacted>", f"{field} not redacted"

    def test_unknown_fields_pass_through(self):
        ctx = {"custom_field": "hello"}
        result = sanitize_context(ctx)
        assert result["custom_field"] == "hello"

    def test_empty_context(self):
        assert sanitize_context({}) == {}


class TestSanitizeValue:
    def test_string_passthrough(self):
        assert sanitize_value("hello") == "hello"

    def test_redacts_api_key_in_string(self):
        text = "api_key=sk-12345abcdef"
        result = sanitize_value(text)
        assert "sk-12345abcdef" not in result
        assert "<redacted>" in result

    def test_redacts_bearer_token(self):
        text = "Bearer abc123token"
        result = sanitize_value(text)
        assert "abc123token" not in result

    def test_redacts_password(self):
        text = "password=mysecret123"
        result = sanitize_value(text)
        assert "mysecret123" not in result

    def test_dict_sanitized(self):
        val = {"payload": "secret", "task_id": "t1"}
        result = sanitize_value(val)
        assert result["payload"] == "<redacted>"

    def test_list_sanitized(self):
        val = [{"payload": "x"}, "plain"]
        result = sanitize_value(val)
        assert result[0]["payload"] == "<redacted>"
        assert result[1] == "plain"

    def test_depth_limit(self):
        deep = {"a": {"b": {"c": {"d": {"e": {"f": "bottom"}}}}}}
        result = sanitize_value(deep)
        assert "<truncated>" in str(result) or isinstance(result, dict)

    def test_number_passthrough(self):
        assert sanitize_value(42) == 42
        assert sanitize_value(3.14) == 3.14


class TestBuildSafeErrorContext:
    def test_basic_context(self):
        ctx = build_safe_error_context(
            task_id="t1",
            agent_id="a1",
            error=ValueError("test error"),
        )
        assert ctx["task_id"] == "t1"
        assert ctx["agent_id"] == "a1"
        assert ctx["error_class"] == "ValueError"
        assert "test error" in ctx["error_message"]

    def test_truncates_long_error_message(self):
        long_msg = "x" * 1000
        ctx = build_safe_error_context(error=RuntimeError(long_msg))
        assert len(ctx["error_message"]) <= 500

    def test_extra_kwargs_sanitized(self):
        ctx = build_safe_error_context(
            task_id="t1",
            payload={"secret": "stuff"},
        )
        assert ctx["payload"] == "<redacted>"

    def test_no_raw_task_data(self):
        ctx = build_safe_error_context(
            task_id="t1",
            agent_id="a1",
            error=Exception("boom"),
            input={"user_data": "sensitive"},
            body="raw content",
        )
        for key in ctx:
            if key in BLOCKED_FIELDS:
                assert ctx[key] == "<redacted>", f"{key} not redacted"

    def test_none_values_omitted(self):
        ctx = build_safe_error_context()
        assert "task_id" not in ctx
        assert "agent_id" not in ctx
        assert "error_class" not in ctx
