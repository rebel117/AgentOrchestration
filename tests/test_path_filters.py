"""Tests for CI path filter coverage validation."""
import pytest
from pathlib import Path
import yaml

WORKFLOW_FILE = Path(__file__).resolve().parent.parent / '.github' / 'workflows' / 'ci.yml'


def _load_workflow():
    """Load CI workflow YAML, handling the 'on' -> True Python-YAML quirk."""
    config = yaml.safe_load(WORKFLOW_FILE.read_text())
    # YAML parses 'on' as boolean True
    return config


def test_ci_workflow_file_exists():
    """CI workflow file should exist."""
    assert WORKFLOW_FILE.exists(), f"CI workflow missing at {WORKFLOW_FILE}"


def test_push_has_path_filters():
    """Push trigger must include path filters to avoid running on irrelevant changes."""
    config = _load_workflow()
    push_cfg = config.get(True, {}).get('push', {})
    paths = push_cfg.get('paths')
    assert paths is not None, "push trigger missing paths filter"
    assert len(paths) > 0, "push paths filter is empty"


def test_pr_has_path_filters():
    """Pull request trigger must include path filters."""
    config = _load_workflow()
    pr_cfg = config.get(True, {}).get('pull_request', {})
    paths = pr_cfg.get('paths')
    assert paths is not None, "pull_request trigger missing paths filter"
    assert len(paths) > 0, "pull_request paths filter is empty"


def test_source_code_covered():
    """src/** must be in path filters."""
    config = _load_workflow()
    for trigger in ['push', 'pull_request']:
        paths = config[True][trigger]['paths']
        assert any('src' in p for p in paths), f"src not covered in {trigger} paths"


def test_release_config_covered():
    """pyproject.toml must be in path filters."""
    config = _load_workflow()
    for trigger in ['push', 'pull_request']:
        paths = config[True][trigger]['paths']
        assert any('pyproject.toml' in p for p in paths), f"pyproject.toml not covered in {trigger} paths"


def test_ci_workflow_self_covered():
    """CI workflow itself must be in path filters."""
    config = _load_workflow()
    for trigger in ['push', 'pull_request']:
        paths = config[True][trigger]['paths']
        assert any('ci.yml' in p for p in paths), f"ci.yml not covered in {trigger} paths"


def test_tests_directory_covered():
    """tests/** must be in path filters."""
    config = _load_workflow()
    for trigger in ['push', 'pull_request']:
        paths = config[True][trigger]['paths']
        assert any('tests' in p for p in paths), f"tests not covered in {trigger} paths"


def test_check_path_filters_script_runs():
    """The check_path_filters script should pass with current config."""
    import subprocess
    result = subprocess.run(
        ['python3', 'scripts/check_path_filters.py'],
        capture_output=True, text=True,
        cwd=Path(__file__).resolve().parent.parent,
    )
    assert result.returncode == 0, f"check_path_filters failed: {result.stdout} {result.stderr}"
