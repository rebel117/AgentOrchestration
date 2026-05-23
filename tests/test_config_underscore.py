import os
import pytest
from src.common.config import Config


class TestConfigEnvUnderscore:
    def test_single_underscore_becomes_dot(self):
        os.environ["AO_DATABASE_HOST"] = "db.example.com"
        try:
            cfg = Config()
            assert cfg.get("database.host") == "db.example.com"
        finally:
            del os.environ["AO_DATABASE_HOST"]

    def test_double_underscore_preserves_literal(self):
        os.environ["AO_API__URL"] = "http://example.com"
        try:
            cfg = Config()
            assert cfg.get("api_url") == "http://example.com"
        finally:
            del os.environ["AO_API__URL"]

    def test_mixed_underscore_and_dot(self):
        os.environ["AO_APP__NAME_SECRET"] = "s3cret"
        try:
            cfg = Config()
            assert cfg.get("app_name.secret") == "s3cret"
        finally:
            del os.environ["AO_APP__NAME_SECRET"]

    def test_no_underscore_is_top_level(self):
        os.environ["AO_PORT"] = "8080"
        try:
            cfg = Config()
            assert cfg.get("port") == "8080"
        finally:
            del os.environ["AO_PORT"]
