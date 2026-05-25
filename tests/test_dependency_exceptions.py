"""Tests for the dependency exception manifest validator."""

import pytest
import yaml
from pathlib import Path
from datetime import date, timedelta
from unittest.mock import patch

# Import the validator functions directly
from scripts.validate_dependency_exceptions import (
    load_manifest,
    validate_entry,
    REQUIRED_FIELDS,
)


class TestValidateEntry:
    """Unit tests for individual entry validation."""

    def _make_valid_entry(self, **overrides):
        entry = {
            "dependency": "requests>=2.28",
            "owner": "platform-team",
            "reason": "Needed for HTTP client until migration to httpx",
            "expiration": (date.today() + timedelta(days=90)).strftime("%Y-%m-%d"),
        }
        entry.update(overrides)
        return entry

    def test_valid_entry_passes(self):
        entry = self._make_valid_entry()
        errors = validate_entry(entry, 0)
        assert errors == []

    @pytest.mark.parametrize("field", REQUIRED_FIELDS)
    def test_missing_required_field(self, field):
        entry = self._make_valid_entry()
        del entry[field]
        errors = validate_entry(entry, 0)
        assert len(errors) == 1
        assert field in errors[0]

    def test_empty_required_field(self):
        entry = self._make_valid_entry(owner="  ")
        errors = validate_entry(entry, 0)
        assert len(errors) == 1
        assert "owner" in errors[0]

    def test_expired_entry_fails(self):
        entry = self._make_valid_entry(expiration="2020-01-01")
        errors = validate_entry(entry, 0)
        assert len(errors) == 1
        assert "expired" in errors[0].lower()

    def test_invalid_date_format(self):
        entry = self._make_valid_entry(expiration="not-a-date")
        errors = validate_entry(entry, 0)
        assert len(errors) == 1
        assert "valid date" in errors[0]

    def test_today_expiration_still_valid(self):
        today_str = date.today().strftime("%Y-%m-%d")
        entry = self._make_valid_entry(expiration=today_str)
        errors = validate_entry(entry, 0)
        assert errors == []

    def test_future_expiration_valid(self):
        future = (date.today() + timedelta(days=1)).strftime("%Y-%m-%d")
        entry = self._make_valid_entry(expiration=future)
        errors = validate_entry(entry, 0)
        assert errors == []


class TestLoadManifest:
    """Tests for manifest loading."""

    def test_load_valid_manifest(self, tmp_path):
        manifest = {
            "exceptions": [
                {
                    "dependency": "foo>=1.0",
                    "owner": "team",
                    "reason": "why",
                    "expiration": "2027-01-01",
                }
            ]
        }
        p = tmp_path / "dependency-exceptions.yml"
        p.write_text(yaml.dump(manifest))
        data = load_manifest(p)
        assert len(data["exceptions"]) == 1

    def test_empty_manifest_returns_empty_dict(self, tmp_path):
        p = tmp_path / "dependency-exceptions.yml"
        p.write_text("")
        data = load_manifest(p)
        assert data == {}

    def test_manifest_with_no_exceptions_key(self, tmp_path):
        p = tmp_path / "dependency-exceptions.yml"
        p.write_text("something_else: true\n")
        data = load_manifest(p)
        assert "exceptions" not in data
