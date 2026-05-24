"""Regression tests for SDK client handling of empty/204 responses."""

import json
from unittest.mock import patch, MagicMock

from src.sdk.client import OrchestratorClient


def _mock_response(status=200, body=b""):
    """Build a mock urllib response."""
    resp = MagicMock()
    resp.status = status
    resp.read.return_value = body
    resp.__enter__ = MagicMock(return_value=resp)
    resp.__exit__ = MagicMock(return_value=False)
    return resp


@patch("src.sdk.client.urlopen")
def test_delete_204_returns_empty_dict(mock_urlopen):
    mock_urlopen.return_value = _mock_response(204, b"")
    client = OrchestratorClient(base_url="https://api.test.local", api_key="key")
    result = client.delete_agent("agent-42")
    assert result == {}


@patch("src.sdk.client.urlopen")
def test_stop_empty_body_returns_empty_dict(mock_urlopen):
    mock_urlopen.return_value = _mock_response(200, b"")
    client = OrchestratorClient(base_url="https://api.test.local", api_key="key")
    result = client.stop_agent("agent-1")
    assert result == {}


@patch("src.sdk.client.urlopen")
def test_whitespace_only_body_returns_empty_dict(mock_urlopen):
    mock_urlopen.return_value = _mock_response(200, b"   \n  ")
    client = OrchestratorClient(base_url="https://api.test.local", api_key="key")
    result = client.delete_agent("agent-x")
    assert result == {}


@patch("src.sdk.client.urlopen")
def test_normal_json_response_decoded(mock_urlopen):
    payload = {"id": "agent-1", "name": "test"}
    mock_urlopen.return_value = _mock_response(200, json.dumps(payload).encode())
    client = OrchestratorClient(base_url="https://api.test.local", api_key="key")
    result = client.get_agent("agent-1")
    assert result == payload


@patch("src.sdk.client.urlopen")
def test_delete_sends_correct_method_and_url(mock_urlopen):
    mock_urlopen.return_value = _mock_response(204, b"")
    client = OrchestratorClient(base_url="https://api.test.local", api_key="tok")
    client.delete_agent("abc")

    req = mock_urlopen.call_args[0][0]
    assert req.get_method() == "DELETE"
    assert "/agents/abc" in req.full_url
