import pytest
import os
from src.common.config import Config, ConfigError


class TestConfigBranchScalarSafety:
    """Regression tests for issue #300: block branch replacement by scalar."""

    def test_env_scalar_cannot_replace_branch(self, tmp_path):
        """A scalar env override should not silently replace a nested branch."""
        config_file = tmp_path / "config.json"
        config_file.write_text('{"app": {"name": "test", "port": 8080}}')
        os.environ["AO_APP"] = "override"
        try:
            with pytest.raises(ConfigError, match="Cannot replace branch"):
                Config(str(config_file))
        finally:
            del os.environ["AO_APP"]

    def test_set_scalar_on_branch_raises(self):
        """Calling set() with a scalar where a dict exists should raise."""
        config = Config()
        config.set("app.name", "test")
        config.set("app.port", 8080)
        with pytest.raises(ConfigError, match="Cannot replace branch"):
            config.set("app", "scalar")

    def test_set_nested_key_through_scalar_raises(self):
        """Setting a nested key when an intermediate is scalar should raise."""
        config = Config()
        config.set("app", "scalar")
        with pytest.raises(ConfigError, match="is a scalar"):
            config.set("app.name", "value")

    def test_set_nested_dict_on_branch_ok(self):
        """Replacing a branch with a dict value is allowed."""
        config = Config()
        config.set("app.name", "old")
        config.set("app", {"name": "new", "extra": True})
        assert config.get("app.name") == "new"
        assert config.get("app.extra") is True

    def test_normal_set_still_works(self):
        """Normal set operations are unaffected by the guard."""
        config = Config()
        config.set("database.host", "localhost")
        config.set("database.port", 5432)
        assert config.get("database.host") == "localhost"
        assert config.get("database.port") == 5432

    def test_load_config_with_env_leaf_override(self, tmp_path):
        """Env overrides that target leaf keys should still work."""
        config_file = tmp_path / "config.json"
        config_file.write_text('{"app": {"name": "test", "port": 8080}}')
        os.environ["AO_APP_NAME"] = "production"
        try:
            config = Config(str(config_file))
            assert config.get("app.name") == "production"
            assert config.get("app.port") == 8080
        finally:
            del os.environ["AO_APP_NAME"]
