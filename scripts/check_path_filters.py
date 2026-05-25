#!/usr/bin/env python3
"""
Check that CI path filters cover all workflow-critical paths.

Reads .github/workflows/ci.yml, extracts the paths filters,
and verifies that critical file patterns are included.
Exits with code 1 if any required pattern is missing.
"""
import sys
import re
from pathlib import Path

WORKFLOW_FILE = Path(__file__).resolve().parent.parent / '.github' / 'workflows' / 'ci.yml'

# Patterns that MUST be covered by path filters.
REQUIRED_PATTERNS = [
    'src/**',
    'tests/**',
    'pyproject.toml',
    '.github/workflows/ci.yml',
]


def extract_path_filters(workflow_text):
    """Pull path entries out of the on.push.paths and on.pull_request.paths blocks."""
    lines = workflow_text.splitlines()
    filters = set()
    in_paths = False
    for line in lines:
        stripped = line.strip()
        if stripped.startswith('paths:'):
            in_paths = True
            continue
        if in_paths:
            if stripped.startswith('- '):
                val = stripped[2:].strip().strip("'\"")
                filters.add(val)
            elif stripped and not stripped.startswith('#'):
                in_paths = False
    return filters


def main():
    if not WORKFLOW_FILE.exists():
        print(f"FAIL: workflow file not found at {WORKFLOW_FILE}")
        sys.exit(1)

    text = WORKFLOW_FILE.read_text()
    filters = extract_path_filters(text)

    missing = []
    for pat in REQUIRED_PATTERNS:
        if pat not in filters:
            missing.append(pat)

    if missing:
        print("FAIL: missing path filter patterns:")
        for m in missing:
            print(f"  - {m}")
        print(f"\nCurrent filters: {sorted(filters)}")
        sys.exit(1)

    print("PASS: all required path filters are present.")
    print(f"Covered patterns: {sorted(filters)}")
    sys.exit(0)


if __name__ == "__main__":
    main()
