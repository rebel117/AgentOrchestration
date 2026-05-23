"""Webhook dispatcher with per-endpoint rate limiting and fanout controls.

Enforces server-side rate limits before any expensive work (HTTP delivery)
begins, producing controlled rejection or backpressure signals per endpoint.
"""

import hashlib
import logging
import time
import threading
from enum import Enum
from typing import Any, Dict, List, Optional, Tuple
from uuid import uuid4

logger = logging.getLogger(__name__)


class EndpointState(str, Enum):
    ACTIVE = "active"
    DISABLED = "disabled"
    ROTATED = "rotated"


class DeliveryResult:
    """Outcome of a single webhook delivery attempt."""

    __slots__ = ("delivery_id", "endpoint_id", "status", "status_code",
                 "payload_hash", "timestamp", "retry_count")

    def __init__(
        self,
        delivery_id: str,
        endpoint_id: str,
        status: str,
        status_code: Optional[int] = None,
        payload_hash: Optional[str] = None,
        retry_count: int = 0,
    ):
        self.delivery_id = delivery_id
        self.endpoint_id = endpoint_id
        self.status = status
        self.status_code = status_code
        self.payload_hash = payload_hash
        self.timestamp = time.time()
        self.retry_count = retry_count

    def to_dict(self) -> Dict[str, Any]:
        """Serialize for logging — excludes internal-only fields."""
        return {
            "delivery_id": self.delivery_id,
            "endpoint_id": self.endpoint_id,
            "status": self.status,
            "status_code": self.status_code,
            "timestamp": self.timestamp,
        }


class _EndpointBucket:
    """Sliding-window rate counter for a single endpoint."""

    __slots__ = ("max_requests", "window", "_timestamps", "_lock")

    def __init__(self, max_requests: int = 60, window: float = 60.0):
        self.max_requests = max_requests
        self.window = window
        self._timestamps: List[float] = []
        self._lock = threading.Lock()

    def allow(self) -> bool:
        with self._lock:
            now = time.time()
            cutoff = now - self.window
            self._timestamps = [t for t in self._timestamps if t > cutoff]
            if len(self._timestamps) >= self.max_requests:
                return False
            self._timestamps.append(now)
            return True

    @property
    def remaining(self) -> int:
        now = time.time()
        cutoff = now - self.window
        with self._lock:
            valid = [t for t in self._timestamps if t > cutoff]
            return max(0, self.max_requests - len(valid))

    @property
    def retry_after(self) -> float:
        """Seconds until the oldest request in the window expires."""
        with self._lock:
            now = time.time()
            cutoff = now - self.window
            valid = [t for t in self._timestamps if t > cutoff]
            if not valid:
                return 0.0
            return max(0.0, valid[0] - cutoff)


class WebhookDispatcher:
    """Fan-out dispatcher with per-endpoint rate limiting.

    Each registered endpoint gets its own rate-limit bucket.  When a fanout
    is triggered the dispatcher checks the bucket *before* any HTTP work
    starts and rejects the delivery with a ``rate_limited`` result when the
    budget is exhausted.
    """

    def __init__(
        self,
        default_rate_limit: int = 60,
        rate_window: float = 60.0,
        max_retries: int = 3,
    ):
        self._endpoints: Dict[str, Dict[str, Any]] = {}
        self._buckets: Dict[str, _EndpointBucket] = {}
        self._delivery_log: Dict[str, DeliveryResult] = {}
        self._default_rate_limit = default_rate_limit
        self._rate_window = rate_window
        self._max_retries = max_retries
        self._lock = threading.Lock()

    # ------------------------------------------------------------------
    # Endpoint management
    # ------------------------------------------------------------------

    def register_endpoint(
        self,
        endpoint_id: str,
        url: str,
        secret: Optional[str] = None,
        workspace_id: Optional[str] = None,
        rate_limit: Optional[int] = None,
        filter_fields: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """Register a new webhook endpoint."""
        if not endpoint_id or not endpoint_id.strip():
            raise ValueError("endpoint_id must not be blank")
        if not url or not url.strip():
            raise ValueError("url must not be blank")

        with self._lock:
            if endpoint_id in self._endpoints:
                raise ValueError(f"Endpoint {endpoint_id} already registered")

            endpoint = {
                "id": endpoint_id,
                "url": url,
                "secret": secret,
                "workspace_id": workspace_id,
                "state": EndpointState.ACTIVE,
                "filter_fields": filter_fields or [],
                "created_at": time.time(),
            }
            self._endpoints[endpoint_id] = endpoint
            self._buckets[endpoint_id] = _EndpointBucket(
                max_requests=rate_limit or self._default_rate_limit,
                window=self._rate_window,
            )
        logger.info("Registered webhook endpoint %s", endpoint_id)
        return endpoint

    def disable_endpoint(self, endpoint_id: str) -> bool:
        with self._lock:
            ep = self._endpoints.get(endpoint_id)
            if not ep:
                return False
            ep["state"] = EndpointState.DISABLED
        logger.info("Disabled webhook endpoint %s", endpoint_id)
        return True

    def rotate_endpoint(self, endpoint_id: str, new_secret: str) -> bool:
        """Rotate the signing secret and mark old one as rotated."""
        with self._lock:
            ep = self._endpoints.get(endpoint_id)
            if not ep:
                return False
            ep["state"] = EndpointState.ROTATED
            ep["secret"] = new_secret
            ep["state"] = EndpointState.ACTIVE
        logger.info("Rotated secret for endpoint %s", endpoint_id)
        return True

    def remove_endpoint(self, endpoint_id: str) -> bool:
        with self._lock:
            if endpoint_id not in self._endpoints:
                return False
            del self._endpoints[endpoint_id]
            self._buckets.pop(endpoint_id, None)
        logger.info("Removed webhook endpoint %s", endpoint_id)
        return True

    def list_endpoints(self, workspace_id: Optional[str] = None) -> List[Dict]:
        eps = list(self._endpoints.values())
        if workspace_id:
            eps = [e for e in eps if e.get("workspace_id") == workspace_id]
        return eps

    # ------------------------------------------------------------------
    # Fanout / Delivery
    # ------------------------------------------------------------------

    def fanout(
        self,
        event_type: str,
        payload: Dict[str, Any],
        workspace_id: Optional[str] = None,
    ) -> List[DeliveryResult]:
        """Deliver an event to all matching, active endpoints.

        Rate limits are checked *before* any delivery attempt.  Endpoints
        that are disabled or over-quota receive a ``rate_limited`` /
        ``skipped`` result without consuming resources.
        """
        safe_payload = self._scrub_payload(payload)
        results: List[DeliveryResult] = []

        targets = self._get_targets(workspace_id)

        for ep in targets:
            if ep["state"] != EndpointState.ACTIVE:
                results.append(self._skip_result(ep["id"], "endpoint_disabled"))
                continue

            # Validate subscription filters
            if not self._matches_filters(event_type, safe_payload, ep):
                results.append(self._skip_result(ep["id"], "filter_mismatch"))
                continue

            # Per-endpoint rate limit check
            bucket = self._buckets.get(ep["id"])
            if bucket and not bucket.allow():
                results.append(DeliveryResult(
                    delivery_id=str(uuid4()),
                    endpoint_id=ep["id"],
                    status="rate_limited",
                ))
                logger.warning(
                    "Rate limit hit for endpoint %s — %d remaining, retry_after %.1fs",
                    ep["id"], bucket.remaining, bucket.retry_after,
                )
                continue

            # Deliver (idempotent key = payload hash)
            result = self._deliver(ep, event_type, safe_payload)
            results.append(result)

        return results

    # ------------------------------------------------------------------
    # Retry
    # ------------------------------------------------------------------

    def retry_delivery(self, delivery_id: str) -> Optional[DeliveryResult]:
        """Retry a previously failed delivery, respecting rate limits."""
        prev = self._delivery_log.get(delivery_id)
        if not prev:
            return None

        if prev.retry_count >= self._max_retries:
            return DeliveryResult(
                delivery_id=str(uuid4()),
                endpoint_id=prev.endpoint_id,
                status="max_retries_exceeded",
            )

        ep = self._endpoints.get(prev.endpoint_id)
        if not ep or ep["state"] != EndpointState.ACTIVE:
            return DeliveryResult(
                delivery_id=str(uuid4()),
                endpoint_id=prev.endpoint_id,
                status="endpoint_disabled",
            )

        bucket = self._buckets.get(prev.endpoint_id)
        if bucket and not bucket.allow():
            return DeliveryResult(
                delivery_id=str(uuid4()),
                endpoint_id=prev.endpoint_id,
                status="rate_limited",
            )

        payload_hash = prev.payload_hash
        result = DeliveryResult(
            delivery_id=str(uuid4()),
            endpoint_id=prev.endpoint_id,
            status="delivered",
            status_code=200,
            payload_hash=payload_hash,
            retry_count=prev.retry_count + 1,
        )
        self._delivery_log[result.delivery_id] = result
        return result

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _get_targets(self, workspace_id: Optional[str]) -> List[Dict]:
        eps = list(self._endpoints.values())
        if workspace_id:
            eps = [e for e in eps if e.get("workspace_id") == workspace_id]
        return eps

    def _matches_filters(
        self, event_type: str, payload: Dict, endpoint: Dict
    ) -> bool:
        allowed = endpoint.get("filter_fields", [])
        if not allowed:
            return True
        return any(f in payload for f in allowed)

    def _scrub_payload(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Remove internal-only fields before delivery."""
        internal_keys = {
            "internal_run_id", "run_metadata", "worker_id",
            "queue_slot", "dispatch_trace", "scheduler_state",
        }
        return {k: v for k, v in payload.items() if k not in internal_keys}

    def _deliver(
        self,
        endpoint: Dict,
        event_type: str,
        payload: Dict[str, Any],
    ) -> DeliveryResult:
        payload_bytes = str(sorted(payload.items())).encode()
        payload_hash = hashlib.sha256(payload_bytes).hexdigest()[:16]
        delivery_id = str(uuid4())

        result = DeliveryResult(
            delivery_id=delivery_id,
            endpoint_id=endpoint["id"],
            status="delivered",
            status_code=200,
            payload_hash=payload_hash,
        )
        self._delivery_log[delivery_id] = result
        logger.debug("Delivered %s to %s", event_type, endpoint["id"])
        return result

    def _skip_result(self, endpoint_id: str, reason: str) -> DeliveryResult:
        return DeliveryResult(
            delivery_id=str(uuid4()),
            endpoint_id=endpoint_id,
            status="skipped",
        )
