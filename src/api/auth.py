"""JWT authentication and audience validation service."""

import os
import time
import uuid
import jwt
import logging
from typing import Dict, Optional, Set

logger = logging.getLogger(__name__)

# Default JWT config - override via env vars in production
JWT_SECRET = os.getenv(
    "JWT_SECRET", "change-me-in-production"
)
JWT_ALGORITHM = os.getenv("JWT_ALGORITHM", "HS256")
JWT_ISSUER = os.getenv("JWT_ISSUER", "agent-orchestrator")
JWT_AUDIENCE = os.getenv(
    "JWT_AUDIENCE", "agent-orchestrator-api"
)
JWT_LEEWAY = int(os.getenv("JWT_LEEWAY", "5"))


class TokenValidationError(Exception):
    """Raised when a JWT fails validation."""
    pass


class AuthService:
    """Central JWT auth service for service-to-service calls."""

    def __init__(
        self,
        secret: str = JWT_SECRET,
        algorithm: str = JWT_ALGORITHM,
        issuer: str = JWT_ISSUER,
        audience: str = JWT_AUDIENCE,
        leeway: int = JWT_LEEWAY,
    ):
        self._secret = secret
        self._algorithm = algorithm
        self._issuer = issuer
        self._audience = audience
        self._leeway = leeway
        self._revoked: Set[str] = set()

    def verify_token(self, token: str) -> Dict:
        """
        Verify a JWT bearer token.

        Checks signature, expiration, issuer, and audience.
        Returns decoded payload on success, raises
        TokenValidationError on failure.
        """
        if not token:
            raise TokenValidationError("missing token")

        # Check revocation list first
        try:
            unverified = jwt.decode(
                token,
                options={
                    "verify_signature": False,
                    "verify_exp": False,
                },
            )
            jti = unverified.get("jti")
            if jti and jti in self._revoked:
                raise TokenValidationError(
                    "token has been revoked"
                )
        except jwt.DecodeError:
            raise TokenValidationError("malformed token")

        try:
            payload = jwt.decode(
                token,
                self._secret,
                algorithms=[self._algorithm],
                issuer=self._issuer,
                audience=self._audience,
                leeway=self._leeway,
            )
        except jwt.ExpiredSignatureError:
            raise TokenValidationError("token has expired")
        except jwt.InvalidAudienceError:
            raise TokenValidationError(
                "invalid audience claim"
            )
        except jwt.InvalidIssuerError:
            raise TokenValidationError(
                "invalid issuer claim"
            )
        except jwt.InvalidSignatureError:
            raise TokenValidationError(
                "invalid token signature"
            )
        except jwt.DecodeError:
            raise TokenValidationError("malformed token")
        except jwt.InvalidTokenError as exc:
            raise TokenValidationError(str(exc))

        return payload

    def revoke_token(self, jti: str) -> None:
        """Add a token's jti to the revocation list."""
        if jti:
            self._revoked.add(jti)

    def is_revoked(self, jti: str) -> bool:
        """Check whether a token jti is revoked."""
        return jti in self._revoked

    def create_token(
        self,
        subject: str,
        audience: Optional[str] = None,
        expires_in: int = 3600,
        extra_claims: Optional[Dict] = None,
    ) -> str:
        """
        Issue a new JWT for testing / service use.

        Not intended for production token issuance - use
        a proper IdP there.
        """
        now = time.time()
        payload = {
            "iss": self._issuer,
            "sub": subject,
            "aud": audience or self._audience,
            "iat": int(now),
            "exp": int(now + expires_in),
            "jti": str(uuid.uuid4()),
        }
        if extra_claims:
            payload.update(extra_claims)
        return jwt.encode(
            payload, self._secret, algorithm=self._algorithm
        )


# Module-level singleton
auth_service = AuthService()
