"""Tests for worker auth token validation — nbf, exp, scope, workspace, anonymous."""

import base64
import json
import pytest

from src.common.auth import validate_worker_token, TokenValidationError


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_token(payload: dict) -> str:
    """Build a minimal JWT-like token with *payload* as the body."""
    header = base64.urlsafe_b64encode(
        json.dumps({"alg": "HS256", "typ": "JWT"}).encode()
    ).rstrip(b"=").decode()
    body = base64.urlsafe_b64encode(
        json.dumps(payload).encode()
    ).rstrip(b"=").decode()
    sig = base64.urlsafe_b64encode(b"fakesig").rstrip(b"=").decode()
    return f"{header}.{body}.{sig}"


# ---------------------------------------------------------------------------
# Token structure
# ---------------------------------------------------------------------------

class TestTokenStructure:
    def test_empty_token_rejected(self):
        claims, err = validate_worker_token("")
        assert err == "empty token"
        assert claims == {}

    def test_malformed_token_rejected(self):
        claims, err = validate_worker_token("not-a-jwt")
        assert err is not None
        assert "malformed" in err

    def test_two_part_token_rejected(self):
        claims, err = validate_worker_token("abc.def")
        assert err is not None

    def test_invalid_base64_rejected(self):
        claims, err = validate_worker_token("abc.!!!@#$.def")
        assert err is not None


# ---------------------------------------------------------------------------
# Not-before (nbf)
# ---------------------------------------------------------------------------

class TestNotBefore:
    def test_valid_nbf_passes(self):
        token = _make_token({"sub": "user1", "nbf": 1000, "exp": 2000})
        claims, err = validate_worker_token(token, now=1500)
        assert err is None
        assert claims["sub"] == "user1"

    def test_nbf_in_future_rejected(self):
        """Token with nbf=3000 used at now=1500 must be denied."""
        token = _make_token({"sub": "user1", "nbf": 3000, "exp": 4000})
        claims, err = validate_worker_token(token, now=1500)
        assert err == "token not yet valid"
        assert claims == {}

    def test_nbf_exactly_now_passes(self):
        """When now == nbf the token should be accepted (boundary)."""
        token = _make_token({"sub": "user1", "nbf": 1000, "exp": 2000})
        claims, err = validate_worker_token(token, now=1000)
        assert err is None

    def test_malformed_nbf_rejected(self):
        token = _make_token({"sub": "user1", "nbf": "not-a-number"})
        claims, err = validate_worker_token(token, now=1500)
        assert err == "malformed nbf claim"


# ---------------------------------------------------------------------------
# Expiration (exp)
# ---------------------------------------------------------------------------

class TestExpiration:
    def test_expired_token_rejected(self):
        token = _make_token({"sub": "user1", "exp": 1000})
        claims, err = validate_worker_token(token, now=1500)
        assert err == "token expired"

    def test_not_expired_passes(self):
        token = _make_token({"sub": "user1", "exp": 2000})
        claims, err = validate_worker_token(token, now=1500)
        assert err is None

    def test_exactly_expired_rejected(self):
        """When now == exp the token is expired (boundary)."""
        token = _make_token({"sub": "user1", "exp": 1000})
        claims, err = validate_worker_token(token, now=1000)
        assert err == "token expired"

    def test_malformed_exp_rejected(self):
        token = _make_token({"sub": "user1", "exp": "bogus"})
        claims, err = validate_worker_token(token, now=1500)
        assert err == "malformed exp claim"


# ---------------------------------------------------------------------------
# Anonymous / missing sub
# ---------------------------------------------------------------------------

class TestAnonymous:
    def test_anonymous_sub_rejected(self):
        token = _make_token({"sub": "anonymous", "exp": 2000})
        claims, err = validate_worker_token(token, now=1500)
        assert err == "anonymous principal denied"

    def test_missing_sub_rejected(self):
        token = _make_token({"exp": 2000})
        claims, err = validate_worker_token(token, now=1500)
        assert err == "anonymous principal denied"


# ---------------------------------------------------------------------------
# Scope
# ---------------------------------------------------------------------------

class TestScope:
    def test_valid_scope_passes(self):
        token = _make_token({"sub": "user1", "scopes": ["read", "worker"], "exp": 2000})
        claims, err = validate_worker_token(token, now=1500, required_scope="worker")
        assert err is None

    def test_missing_scope_rejected(self):
        token = _make_token({"sub": "user1", "scopes": ["read"], "exp": 2000})
        claims, err = validate_worker_token(token, now=1500, required_scope="worker")
        assert err == "insufficient scope"

    def test_scope_string_comma_separated(self):
        token = _make_token({"sub": "user1", "scopes": "read, worker", "exp": 2000})
        claims, err = validate_worker_token(token, now=1500, required_scope="worker")
        assert err is None

    def test_space_separated_scope_claim(self):
        token = _make_token({"sub": "user1", "scope": "read worker", "exp": 2000})
        claims, err = validate_worker_token(token, now=1500, required_scope="worker")
        assert err is None


# ---------------------------------------------------------------------------
# Workspace isolation
# ---------------------------------------------------------------------------

class TestWorkspace:
    def test_matching_workspace_passes(self):
        token = _make_token({"sub": "user1", "workspace": "ws-abc", "exp": 2000})
        claims, err = validate_worker_token(token, now=1500, workspace="ws-abc")
        assert err is None

    def test_mismatched_workspace_rejected(self):
        token = _make_token({"sub": "user1", "workspace": "ws-abc", "exp": 2000})
        claims, err = validate_worker_token(token, now=1500, workspace="ws-xyz")
        assert err == "workspace mismatch"

    def test_missing_workspace_rejected(self):
        token = _make_token({"sub": "user1", "exp": 2000})
        claims, err = validate_worker_token(token, now=1500, workspace="ws-abc")
        assert err == "workspace mismatch"


# ---------------------------------------------------------------------------
# Combined — stale + revoked + insufficient
# ---------------------------------------------------------------------------

class TestCombinedChecks:
    def test_stale_and_wrong_scope(self):
        """Even with wrong scope, nbf check runs first and wins."""
        token = _make_token({"sub": "user1", "nbf": 3000, "scopes": [], "exp": 4000})
        claims, err = validate_worker_token(token, now=1500, required_scope="admin")
        assert err == "token not yet valid"

    def test_expired_and_wrong_workspace(self):
        token = _make_token({"sub": "user1", "exp": 1000, "workspace": "wrong"})
        claims, err = validate_worker_token(token, now=1500, workspace="correct")
        assert err == "token expired"

    def test_valid_token_with_all_checks(self):
        token = _make_token({
            "sub": "worker-42",
            "nbf": 1000,
            "exp": 2000,
            "scopes": ["worker:execute"],
            "workspace": "ws-prod",
        })
        claims, err = validate_worker_token(
            token,
            now=1500,
            required_scope="worker:execute",
            workspace="ws-prod",
        )
        assert err is None
        assert claims["sub"] == "worker-42"
        assert claims["workspace"] == "ws-prod"
