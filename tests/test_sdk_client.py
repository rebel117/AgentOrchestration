import pytest
from unittest.mock import patch, MagicMock
from src.sdk.client import OrchestratorClient


class TestOrchestratorClient:
    def setup_method(self):
        self.client = OrchestratorClient(base_url="http://localhost:9999", api_key="test-key")

    def test_register_agent_rejects_empty_name(self):
        with pytest.raises(ValueError, match="must not be blank"):
            self.client.register_agent("", "worker")

    def test_register_agent_rejects_whitespace_only_name(self):
        with pytest.raises(ValueError, match="must not be blank"):
            self.client.register_agent("   ", "worker")

    def test_register_agent_rejects_none_name(self):
        with pytest.raises(ValueError):
            self.client.register_agent(None, "worker")

    def test_register_agent_strips_name_whitespace(self):
        with patch.object(self.client, "_request") as mock_req:
            mock_req.return_value = {"id": "abc"}
            result = self.client.register_agent("  my-agent  ", "worker")
            mock_req.assert_called_once_with("POST", "/agents", {
                "name": "my-agent",
                "agent_type": "worker",
                "config": {},
            })
            assert result == {"id": "abc"}

    @patch("src.sdk.client.urlopen")
    def test_register_agent_valid_name(self, mock_urlopen):
        mock_resp = MagicMock()
        mock_resp.read.return_value = b'{"id": "agent-123"}'
        mock_resp.__enter__ = lambda s: s
        mock_resp.__exit__ = MagicMock(return_value=False)
        mock_urlopen.return_value = mock_resp
        result = self.client.register_agent("test-agent", "worker")
        assert result["id"] == "agent-123"
