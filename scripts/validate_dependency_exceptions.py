#!/usr/bin/env python3
"""Validate the dependency review exception manifest.

Checks that every entry in .github/dependency-exceptions.yml has the
required fields (dependency, owner, reason, expiration) and that no
exception has expired.  Exits non-zero on any validation failure so it
can be used as a CI gate.
"""

import sys
import yaml
from datetime import datetime, date
from pathlib import Path

REQUIRED_FIELDS = ("dependency", "owner", "reason", "expiration")
MANIFEST_PATH = Path(__file__).resolve().parent.parent / ".github" / "dependency-exceptions.yml"


def load_manifest(path: Path) -> dict:
    with open(path) as f:
        return yaml.safe_load(f) or {}


def validate_entry(entry: dict, index: int) -> list[str]:
    errors: list[str] = []
    for field in REQUIRED_FIELDS:
        if field not in entry or not str(entry[field]).strip():
            errors.append(
                f"  entry #{index + 1}: missing or empty required field '{field}'"
            )

    # Check expiration format and whether the exception has expired
    exp = entry.get("expiration", "")
    if exp:
        try:
            exp_date = datetime.strptime(str(exp), "%Y-%m-%d").date()
        except ValueError:
            errors.append(
                f"  entry #{index + 1}: expiration '{exp}' is not a valid date "
                f"(expected YYYY-MM-DD)"
            )
        else:
            if exp_date < date.today():
                errors.append(
                    f"  entry #{index + 1}: dependency '{entry.get('dependency')}' "
                    f"expired on {exp} — please remove or renew"
                )
    return errors


def main() -> int:
    if not MANIFEST_PATH.exists():
        print("FAIL: manifest not found at", MANIFEST_PATH)
        return 1

    manifest = load_manifest(MANIFEST_PATH)
    exceptions = manifest.get("exceptions") or []

    all_errors: list[str] = []
    for i, entry in enumerate(exceptions):
        all_errors.extend(validate_entry(entry, i))

    if all_errors:
        print("Dependency exception validation FAILED:")
        for err in all_errors:
            print(err)
        return 1

    active = len(exceptions)
    print(f"Dependency exception validation passed ({active} active exception(s)).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
