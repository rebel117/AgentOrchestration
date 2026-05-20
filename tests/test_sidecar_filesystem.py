"""Tests for sidecar read-only filesystem enforcement."""

import pytest
import yaml
from pathlib import Path
from unittest.mock import patch, MagicMock

from src.infra.sidecar_validator import (
    _load_compose,
    get_sidecar_services,
    validate_read_only,
    validate_tmpfs,
    validate_all,
    check,
    COMPOSE_PATH,
)


class TestLoadCompose:
    def test_loads_successfully(self):
        compose = _load_compose(COMPOSE_PATH)
        assert "services" in compose

    def test_file_not_found(self, tmp_path):
        with pytest.raises(FileNotFoundError):
            _load_compose(tmp_path / "nonexistent.yml")


class TestGetSidecarServices:
    def test_excludes_main_service(self):
        compose = _load_compose(COMPOSE_PATH)
        sidecars = get_sidecar_services(compose)
        names = [n for n, _ in sidecars]
        assert "orchestrator" not in names

    def test_all_sidecars_are_returned(self):
        compose = _load_compose(COMPOSE_PATH)
        sidecars = get_sidecar_services(compose)
        assert len(sidecars) >= 1


class TestValidateReadOnly:
    def test_compliant_service(self):
        cfg = {"read_only": True, "tmpfs": ["/tmp:rw"]}
        assert validate_read_only("test-svc", cfg) == []

    def test_missing_read_only(self):
        cfg = {"tmpfs": ["/tmp:rw"]}
        violations = validate_read_only("test-svc", cfg)
        assert len(violations) == 1
        assert "read_only" in violations[0]

    def test_read_only_false(self):
        cfg = {"read_only": False, "tmpfs": ["/tmp:rw"]}
        violations = validate_read_only("test-svc", cfg)
        assert len(violations) == 1


class TestValidateTmpfs:
    def test_has_tmp_mount(self):
        cfg = {"tmpfs": ["/tmp:rw,noexec,size=32m"]}
        assert validate_tmpfs("test-svc", cfg) == []

    def test_no_tmpfs_at_all(self):
        cfg = {}
        violations = validate_tmpfs("test-svc", cfg)
        assert len(violations) >= 1
        assert "no tmpfs" in violations[0]

    def test_tmpfs_without_tmp(self):
        cfg = {"tmpfs": ["/var/run:rw"]}
        violations = validate_tmpfs("test-svc", cfg)
        assert len(violations) == 1
        assert "/tmp" in violations[0]


class TestValidateAll:
    def test_real_compose_passes(self):
        results = validate_all(COMPOSE_PATH)
        for name, violations in results.items():
            assert violations == [], (
                f"Sidecar '{name}' has violations: {violations}"
            )

    def test_detects_non_compliant_sidecar(self, tmp_path):
        bad_compose = {
            "services": {
                "orchestrator": {"build": "."},
                "leaky-sidecar": {
                    "build": ".",
                },
            }
        }
        path = tmp_path / "docker-compose.yml"
        path.write_text(yaml.dump(bad_compose))
        results = validate_all(path)
        assert len(results["leaky-sidecar"]) >= 2


class TestCheck:
    def test_check_returns_true_for_good_compose(self):
        assert check() is True

    def test_check_returns_false_for_bad_compose(self, tmp_path):
        bad_compose = {
            "services": {
                "orchestrator": {"build": "."},
                "broken": {"build": "."},
            }
        }
        path = tmp_path / "docker-compose.yml"
        path.write_text(yaml.dump(bad_compose))
        with patch("src.infra.sidecar_validator.validate_all") as mock_va:
            mock_va.return_value = {"broken": ["Service 'broken' is missing 'read_only: true'."]}
            assert check() is False
