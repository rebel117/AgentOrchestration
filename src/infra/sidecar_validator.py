"""Sidecar filesystem validator.

Parses the project docker-compose config and enforces that every sidecar
service runs with a read-only root filesystem plus explicit tmpfs mounts.
"""

import yaml
from pathlib import Path
from typing import Any, Dict, List, Tuple

COMPOSE_PATH = Path(__file__).resolve().parents[2] / "infra" / "docker-compose.yml"

# Services that are intentionally excluded from the read-only requirement.
# Only the main application service is allowed a writable root.
_MAIN_SERVICE_NAMES = {"orchestrator"}


def _load_compose(path: Path = COMPOSE_PATH) -> Dict[str, Any]:
    """Load and return the parsed compose file."""
    if not path.exists():
        raise FileNotFoundError(f"Compose file not found: {path}")
    with open(path) as fh:
        return yaml.safe_load(fh)


def get_sidecar_services(
    compose: Dict[str, Any] = None,
) -> List[Tuple[str, Dict[str, Any]]]:
    """Return (name, config) pairs for every service that is NOT a main service."""
    if compose is None:
        compose = _load_compose()
    services = compose.get("services", {})
    return [
        (name, cfg)
        for name, cfg in services.items()
        if name not in _MAIN_SERVICE_NAMES
    ]


def validate_read_only(sidecar_name: str, cfg: Dict[str, Any]) -> List[str]:
    """Check a single sidecar config for read-only compliance.

    Returns a list of violations (empty = compliant).
    """
    violations: List[str] = []
    if not cfg.get("read_only"):
        violations.append(
            f"Service '{sidecar_name}' is missing 'read_only: true'."
        )
    return violations


def validate_tmpfs(sidecar_name: str, cfg: Dict[str, Any]) -> List[str]:
    """Check that a sidecar has at least one tmpfs mount for /tmp.

    Returns a list of violations (empty = compliant).
    """
    violations: List[str] = []
    tmpfs = cfg.get("tmpfs", [])
    if not tmpfs:
        violations.append(
            f"Service '{sidecar_name}' has no tmpfs mounts defined."
        )
        return violations

    has_tmp = any(
        isinstance(m, str) and m.startswith("/tmp")
        or isinstance(m, dict) and str(list(m.keys())[0]).startswith("/tmp")
        for m in tmpfs
    )
    if not has_tmp:
        violations.append(
            f"Service '{sidecar_name}' is missing a /tmp tmpfs mount."
        )
    return violations


def validate_all(
    compose_path: Path = COMPOSE_PATH,
) -> Dict[str, List[str]]:
    """Validate every sidecar service in the compose file.

    Returns a dict mapping service name -> list of violations.
    Services with no violations are still included with an empty list.
    """
    compose = _load_compose(compose_path)
    results: Dict[str, List[str]] = {}
    for name, cfg in get_sidecar_services(compose):
        results[name] = validate_read_only(name, cfg) + validate_tmpfs(name, cfg)
    return results


def check() -> bool:
    """Convenience entry-point used by CI. Returns True when all sidecars pass."""
    results = validate_all()
    ok = True
    for name, violations in results.items():
        if violations:
            ok = False
            for v in violations:
                print(f"FAIL: {v}")
        else:
            print(f"OK:   '{name}' is read-only compliant.")
    return ok
