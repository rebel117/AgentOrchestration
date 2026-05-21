"""Regression tests for OrchestratorClient API key validation.

Covers:
- Missing api_key argument + missing env var -> raises MissingAPIKeyError
- Blank/whitespace-only api_key -> raises MissingAPIKeyError
- Valid api_key via argument -> succeeds
- Valid api_key via env var -> succeeds
- api_key argument takes precedence over env var
"""

import os
import pytest

from src.sdk.client import OrchestratorClient, MissingAPIKeyError


class TestAPIKeyValidation:
    """Test that the client rejects missing or blank API keys early."""

    def test_missing_key_no_env(self, monkeypatch):
        """No argument, no env var -> raises MissingAPIKeyError."""
        monkeypatch.delenv("AO_API_KEY", raising=False)
        with pytest.raises(MissingAPIKeyError, match="AO_API_KEY is not set"):
            OrchestratorClient()

    def test_blank_key_argument(self, monkeypatch):
        """Blank string argument -> raises MissingAPIKeyError."""
        monkeypatch.delenv("AO_API_KEY", raising=False)
        with pytest.raises(MissingAPIKeyError):
            OrchestratorClient(api_key="")

    def test_whitespace_key_argument(self, monkeypatch):
        """Whitespace-only argument -> raises MissingAPIKeyError."""
        monkeypatch.delenv("AO_API_KEY", raising=False)
        with pytest.raises(MissingAPIKeyError):
            OrchestratorClient(api_key="   ")

    def test_blank_env_var(self, monkeypatch):
        """Env var set to blank -> raises MissingAPIKeyError."""
        monkeypatch.setenv("AO_API_KEY", "")
        with pytest.raises(MissingAPIKeyError):
            OrchestratorClient()

    def test_whitespace_env_var(self, monkeypatch):
        """Env var set to whitespace -> raises MissingAPIKeyError."""
        monkeypatch.setenv("AO_API_KEY", "   ")
        with pytest.raises(MissingAPIKeyError):
            OrchestratorClient()

    def test_valid_key_argument(self, monkeypatch):
        """Valid key via argument -> client created successfully."""
        monkeypatch.delenv("AO_API_KEY", raising=False)
        client = OrchestratorClient(api_key="sk-test-123")
        assert client.api_key == "sk-test-123"

    def test_valid_key_env(self, monkeypatch):
        """Valid key via env var -> client created successfully."""
        monkeypatch.setenv("AO_API_KEY", "sk-env-key")
        client = OrchestratorClient()
        assert client.api_key == "sk-env-key"

    def test_argument_overrides_env(self, monkeypatch):
        """Explicit argument takes precedence over env var."""
        monkeypatch.setenv("AO_API_KEY", "sk-env-key")
        client = OrchestratorClient(api_key="sk-arg-key")
        assert client.api_key == "sk-arg-key"

    def test_custom_base_url(self, monkeypatch):
        """Custom base_url works alongside valid key."""
        monkeypatch.delenv("AO_API_KEY", raising=False)
        client = OrchestratorClient(
            base_url="https://custom.example.com",
            api_key="sk-test-123",
        )
        assert client.base_url == "https://custom.example.com"
        assert client.api_key == "sk-test-123"

    def test_error_is_value_error_subclass(self, monkeypatch):
        """MissingAPIKeyError is a ValueError subclass for backward compat."""
        monkeypatch.delenv("AO_API_KEY", raising=False)
        with pytest.raises(ValueError):
            OrchestratorClient()
