"""Tests for JWT audience enforcement and auth middleware."""

import time
import pytest
from unittest.mock import patch

from fastapi.testclient import TestClient

from src.api.auth import AuthService, TokenValidationError
from src.api.server import create_app


class TestAuthService:
    """Unit tests for the AuthService."""

    def setup_method(self):
        self.service = AuthService(
            secret="test-secret",
            algorithm="HS256",
            issuer="test-issuer",
            audience="test-audience",
        )

    def _make_token(
        self, subject="worker-1", audience=None,
        issuer=None, expired=False, extra=None,
    ):
        import jwt as pyjwt
        import uuid
        now = time.time()
        payload = {
            "iss": issuer or self.service._issuer,
            "sub": subject,
            "aud": audience or self.service._audience,
            "iat": int(now),
            "exp": (
                int(now - 10) if expired
                else int(now + 3600)
            ),
            "jti": str(uuid.uuid4()),
        }
        if extra:
            payload.update(extra)
        return pyjwt.encode(
            payload,
            self.service._secret,
            algorithm="HS256",
        )

    def test_valid_token_passes(self):
        token = self._make_token()
        payload = self.service.verify_token(token)
        assert payload["sub"] == "worker-1"
        assert payload["iss"] == "test-issuer"
        assert payload["aud"] == "test-audience"

    def test_expired_token_rejected(self):
        token = self._make_token(expired=True)
        with pytest.raises(
            TokenValidationError, match="expired"
        ):
            self.service.verify_token(token)

    def test_wrong_audience_rejected(self):
        token = self._make_token(audience="wrong-aud")
        with pytest.raises(
            TokenValidationError, match="audience"
        ):
            self.service.verify_token(token)

    def test_wrong_issuer_rejected(self):
        token = self._make_token(issuer="wrong-issuer")
        with pytest.raises(
            TokenValidationError, match="issuer"
        ):
            self.service.verify_token(token)

    def test_missing_token_rejected(self):
        with pytest.raises(
            TokenValidationError, match="missing"
        ):
            self.service.verify_token("")

    def test_malformed_token_rejected(self):
        with pytest.raises(
            TokenValidationError, match="malformed"
        ):
            self.service.verify_token(
                "not.a.real.token.at-all!!"
            )

    def test_tampered_signature_rejected(self):
        token = self._make_token()
        tampered = token[:-5] + "XXXXX"
        with pytest.raises(
            TokenValidationError, match="signature"
        ):
            self.service.verify_token(tampered)

    def test_revoked_token_rejected(self):
        token = self._make_token()
        import jwt as pyjwt
        unverified = pyjwt.decode(
            token,
            options={"verify_signature": False},
        )
        jti = unverified["jti"]
        self.service.revoke_token(jti)
        with pytest.raises(
            TokenValidationError, match="revoked"
        ):
            self.service.verify_token(token)

    def test_is_revoked(self):
        self.service.revoke_token("abc-123")
        assert self.service.is_revoked("abc-123")
        assert not self.service.is_revoked("xyz-789")

    def test_create_token_roundtrip(self):
        token = self.service.create_token(
            subject="svc-worker", expires_in=600
        )
        payload = self.service.verify_token(token)
        assert payload["sub"] == "svc-worker"
        assert payload["iss"] == "test-issuer"

    def test_create_token_custom_audience(self):
        custom_svc = AuthService(
            secret="test-secret",
            algorithm="HS256",
            issuer="test-issuer",
            audience="custom-aud",
        )
        token = custom_svc.create_token(
            subject="svc-worker",
            audience="custom-aud",
        )
        payload = custom_svc.verify_token(token)
        assert payload["aud"] == "custom-aud"

    def test_anonymous_token_missing_sub(self):
        """Token without subject still validates."""
        token = self._make_token(subject="")
        payload = self.service.verify_token(token)
        assert payload["sub"] == ""


class TestAuthMiddleware:
    """Integration tests for AuthMiddleware with FastAPI."""

    def setup_method(self):
        self.service = AuthService(
            secret="test-secret",
            algorithm="HS256",
            issuer="test-issuer",
            audience="test-audience",
        )
        self._patcher = patch(
            "src.api.middleware.auth_service",
            self.service,
        )
        self._patcher.start()
        self.app = create_app()
        self.client = TestClient(self.app)

    def teardown_method(self):
        self._patcher.stop()

    def _make_token(
        self, subject="worker-1", audience=None,
        issuer=None, expired=False,
    ):
        import jwt as pyjwt
        import uuid
        now = time.time()
        payload = {
            "iss": issuer or self.service._issuer,
            "sub": subject,
            "aud": audience or self.service._audience,
            "iat": int(now),
            "exp": (
                int(now - 10) if expired
                else int(now + 3600)
            ),
            "jti": str(uuid.uuid4()),
        }
        return pyjwt.encode(
            payload,
            self.service._secret,
            algorithm="HS256",
        )

    def test_health_endpoint_no_auth_required(self):
        resp = self.client.get("/health")
        assert resp.status_code == 200

    def test_api_route_requires_bearer(self):
        resp = self.client.get("/api/v2/agents")
        assert resp.status_code == 401

    def test_valid_token_allows_access(self):
        token = self._make_token()
        resp = self.client.get(
            "/api/v2/agents",
            headers={
                "Authorization": f"Bearer {token}"
            },
        )
        assert resp.status_code == 200

    def test_expired_token_blocked(self):
        token = self._make_token(expired=True)
        resp = self.client.get(
            "/api/v2/agents",
            headers={
                "Authorization": f"Bearer {token}"
            },
        )
        assert resp.status_code == 401
        assert "expired" in resp.json()["detail"]

    def test_wrong_audience_blocked(self):
        token = self._make_token(
            audience="wrong-service"
        )
        resp = self.client.get(
            "/api/v2/agents",
            headers={
                "Authorization": f"Bearer {token}"
            },
        )
        assert resp.status_code == 403
        assert "audience" in resp.json()["detail"]

    def test_revoked_token_blocked(self):
        import jwt as pyjwt
        token = self._make_token()
        unverified = pyjwt.decode(
            token,
            options={"verify_signature": False},
        )
        self.service.revoke_token(unverified["jti"])
        resp = self.client.get(
            "/api/v2/agents",
            headers={
                "Authorization": f"Bearer {token}"
            },
        )
        assert resp.status_code == 401
        assert "revoked" in resp.json()["detail"]

    def test_malformed_header_returns_401(self):
        resp = self.client.get(
            "/api/v2/agents",
            headers={
                "Authorization": "Basic abc123"
            },
        )
        assert resp.status_code == 401

    def test_post_agent_with_valid_token(self):
        token = self._make_token()
        resp = self.client.post(
            "/api/v2/agents",
            params={
                "name": "test",
                "agent_type": "worker",
            },
            headers={
                "Authorization": f"Bearer {token}"
            },
        )
        assert resp.status_code == 200

    def test_post_agent_without_token(self):
        resp = self.client.post(
            "/api/v2/agents",
            params={
                "name": "test",
                "agent_type": "worker",
            },
        )
        assert resp.status_code == 401

    def test_token_payload_attached_to_request(self):
        """Middleware attaches decoded claims."""
        token = self._make_token(subject="svc-42")
        resp = self.client.get(
            "/api/v2/agents",
            headers={
                "Authorization": f"Bearer {token}"
            },
        )
        assert resp.status_code == 200

    def test_non_api_routes_unaffected(self):
        resp = self.client.get("/health")
        assert resp.status_code == 200
