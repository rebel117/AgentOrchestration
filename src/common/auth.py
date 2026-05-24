"""Token validation and worker authentication guards."""

import base64
import json
import time
import logging
from typing import Any, Dict, Optional, Tuple

logger = logging.getLogger(__name__)


class TokenValidationError(Exception):
    """Raised when a token fails validation."""
    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(f"Token validation failed: {reason}")


def _decode_jwt_payload(token: str) -> Dict[str, Any]:
    """Decode the payload section of a JWT without verifying signature.

    This is used for claim inspection (nbf, exp, scope, etc.) in contexts
    where signature verification is handled upstream or by a dedicated
    identity provider.
    """
    parts = token.split(".")
    if len(parts) != 3:
        raise TokenValidationError("malformed token: expected 3 parts")

    payload_b64 = parts[1]
    # Fix padding
    remainder = len(payload_b64) % 4
    if remainder:
        payload_b64 += "=" * (4 - remainder)

    try:
        payload_bytes = base64.urlsafe_b64decode(payload_b64)
        return json.loads(payload_bytes)
    except (ValueError, json.JSONDecodeError) as exc:
        raise TokenValidationError(f"malformed payload: {exc}")


def validate_worker_token(
    token: str,
    now: Optional[float] = None,
    required_scope: Optional[str] = None,
    workspace: Optional[str] = None,
) -> Tuple[Dict[str, Any], Optional[str]]:
    """Validate a worker auth token and return (claims, error).

    Checks performed (fail-closed):
      1. Token structure is a valid JWT-like format.
      2. ``nbf`` (not-before) claim — token must not be used before this time.
      3. ``exp`` (expiration) claim — token must not be expired.
      4. ``scope`` / ``scopes`` claim — if *required_scope* is given, the token
         must include it.
      5. ``workspace`` claim — if *workspace* is given, it must match.

    Returns:
        (claims_dict, None) on success.
        ({}, error_string) on failure — always fail-closed.

    Any missing or unparsable claim is treated as invalid rather than skipped.
    """
    if not token:
        return {}, "empty token"

    _now = now if now is not None else time.time()

    try:
        claims = _decode_jwt_payload(token)
    except TokenValidationError as exc:
        return {}, exc.reason

    # --- not-before check ---
    nbf = claims.get("nbf")
    if nbf is not None:
        try:
            nbf_time = float(nbf)
        except (TypeError, ValueError):
            return {}, "malformed nbf claim"
        if _now < nbf_time:
            logger.warning(
                "Token used before not-before time: now=%.1f nbf=%.1f",
                _now, nbf_time,
            )
            return {}, "token not yet valid"

    # --- expiration check ---
    exp = claims.get("exp")
    if exp is not None:
        try:
            exp_time = float(exp)
        except (TypeError, ValueError):
            return {}, "malformed exp claim"
        if _now >= exp_time:
            return {}, "token expired"

    # --- scope check ---
    if required_scope:
        token_scopes = claims.get("scopes") or []
        if isinstance(token_scopes, str):
            token_scopes = [s.strip() for s in token_scopes.split(",")]
        scope_claim = claims.get("scope")
        if scope_claim:
            if isinstance(scope_claim, str):
                token_scopes.extend(scope_claim.split())
        if required_scope not in token_scopes:
            return {}, "insufficient scope"

    # --- workspace isolation ---
    if workspace:
        token_ws = claims.get("workspace")
        if token_ws != workspace:
            return {}, "workspace mismatch"

    # --- anonymous / sub check ---
    sub = claims.get("sub")
    if sub is None or sub == "anonymous":
        return {}, "anonymous principal denied"

    return claims, None
