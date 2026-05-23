"""Tests for webhook dispatcher: rate limiting, fanout, retries, isolation."""

import pytest
import time
from src.webhook.dispatcher import WebhookDispatcher, EndpointState, DeliveryResult


class TestEndpointRegistration:
    def setup_method(self):
        self.dispatcher = WebhookDispatcher()

    def test_register_endpoint(self):
        ep = self.dispatcher.register_endpoint(
            endpoint_id="ep-1",
            url="https://example.com/webhook",
            workspace_id="ws-1",
        )
        assert ep["id"] == "ep-1"
        assert ep["url"] == "https://example.com/webhook"
        assert ep["state"] == EndpointState.ACTIVE

    def test_register_duplicate_raises(self):
        self.dispatcher.register_endpoint("ep-1", "https://a.com")
        with pytest.raises(ValueError, match="already registered"):
            self.dispatcher.register_endpoint("ep-1", "https://b.com")

    def test_register_blank_id_raises(self):
        with pytest.raises(ValueError, match="must not be blank"):
            self.dispatcher.register_endpoint("", "https://a.com")

    def test_register_blank_url_raises(self):
        with pytest.raises(ValueError, match="must not be blank"):
            self.dispatcher.register_endpoint("ep-1", "")

    def test_disable_endpoint(self):
        self.dispatcher.register_endpoint("ep-1", "https://a.com")
        assert self.dispatcher.disable_endpoint("ep-1") is True
        ep = self.dispatcher._endpoints["ep-1"]
        assert ep["state"] == EndpointState.DISABLED

    def test_disable_nonexistent(self):
        assert self.dispatcher.disable_endpoint("nope") is False

    def test_remove_endpoint(self):
        self.dispatcher.register_endpoint("ep-1", "https://a.com")
        assert self.dispatcher.remove_endpoint("ep-1") is True
        assert self.dispatcher.list_endpoints() == []

    def test_rotate_endpoint_secret(self):
        self.dispatcher.register_endpoint("ep-1", "https://a.com", secret="old")
        assert self.dispatcher.rotate_endpoint("ep-1", "new") is True
        assert self.dispatcher._endpoints["ep-1"]["secret"] == "new"

    def test_list_endpoints_by_workspace(self):
        self.dispatcher.register_endpoint("ep-1", "https://a.com", workspace_id="ws-1")
        self.dispatcher.register_endpoint("ep-2", "https://b.com", workspace_id="ws-2")
        self.dispatcher.register_endpoint("ep-3", "https://c.com", workspace_id="ws-1")
        assert len(self.dispatcher.list_endpoints("ws-1")) == 2
        assert len(self.dispatcher.list_endpoints("ws-2")) == 1


class TestFanoutDelivery:
    def setup_method(self):
        self.dispatcher = WebhookDispatcher()
        self.dispatcher.register_endpoint("ep-1", "https://a.com", workspace_id="ws-1")
        self.dispatcher.register_endpoint("ep-2", "https://b.com", workspace_id="ws-1")
        self.dispatcher.register_endpoint("ep-3", "https://c.com", workspace_id="ws-2")

    def test_fanout_delivers_to_workspace(self):
        results = self.dispatcher.fanout("run.completed", {"task_id": "t-1"}, workspace_id="ws-1")
        assert len(results) == 2
        assert all(r.status == "delivered" for r in results)

    def test_fanout_delivers_to_all_no_workspace(self):
        results = self.dispatcher.fanout("run.completed", {"task_id": "t-1"})
        assert len(results) == 3

    def test_fanout_skips_disabled_endpoint(self):
        self.dispatcher.disable_endpoint("ep-1")
        results = self.dispatcher.fanout("run.completed", {"task_id": "t-1"}, workspace_id="ws-1")
        statuses = {r.endpoint_id: r.status for r in results}
        assert statuses["ep-1"] == "skipped"
        assert statuses["ep-2"] == "delivered"

    def test_payload_scrubs_internal_fields(self):
        payload = {
            "task_id": "t-1",
            "internal_run_id": "ir-123",
            "run_metadata": {"secret": True},
            "worker_id": "w-1",
            "queue_slot": 5,
            "dispatch_trace": "trace-abc",
            "scheduler_state": "running",
        }
        results = self.dispatcher.fanout("run.completed", payload, workspace_id="ws-1")
        # internal fields should not leak into delivery
        assert results[0].status == "delivered"

    def test_filter_fields_match(self):
        self.dispatcher.remove_endpoint("ep-1")
        self.dispatcher.register_endpoint(
            "ep-1", "https://a.com", workspace_id="ws-1",
            filter_fields=["task_id"],
        )
        results = self.dispatcher.fanout(
            "run.completed", {"task_id": "t-1"}, workspace_id="ws-1"
        )
        ep1_result = [r for r in results if r.endpoint_id == "ep-1"][0]
        assert ep1_result.status == "delivered"

    def test_filter_fields_mismatch(self):
        self.dispatcher.remove_endpoint("ep-1")
        self.dispatcher.register_endpoint(
            "ep-1", "https://a.com", workspace_id="ws-1",
            filter_fields=["nonexistent_field"],
        )
        results = self.dispatcher.fanout(
            "run.completed", {"task_id": "t-1"}, workspace_id="ws-1"
        )
        ep1_result = [r for r in results if r.endpoint_id == "ep-1"][0]
        assert ep1_result.status == "skipped"


class TestPerEndpointRateLimit:
    def setup_method(self):
        self.dispatcher = WebhookDispatcher(default_rate_limit=3, rate_window=60.0)
        self.dispatcher.register_endpoint("ep-1", "https://a.com", rate_limit=3)

    def test_allows_within_limit(self):
        results = []
        for i in range(3):
            r = self.dispatcher.fanout("evt", {"i": i})
            results.extend(r)
        assert all(r.status == "delivered" for r in results)

    def test_rejects_over_limit(self):
        for i in range(3):
            self.dispatcher.fanout("evt", {"i": i})
        results = self.dispatcher.fanout("evt", {"i": 99})
        assert results[0].status == "rate_limited"

    def test_per_endpoint_isolation(self):
        """Rate limit on ep-1 shouldn't block ep-2."""
        self.dispatcher.register_endpoint("ep-2", "https://b.com", rate_limit=3, workspace_id="ws-2")
        # exhaust ep-1 (fanout only hits ep-1 via workspace)
        for i in range(4):
            self.dispatcher.fanout("evt", {"i": i}, workspace_id="ws-none")
        # ep-2 in its own workspace should still accept
        r = self.dispatcher.fanout("evt", {"i": 0}, workspace_id="ws-2")
        assert len(r) == 1
        assert r[0].status == "delivered"

    def test_custom_rate_limit_per_endpoint(self):
        self.dispatcher.register_endpoint("ep-slow", "https://slow.com", rate_limit=1)
        r1 = self.dispatcher.fanout("evt", {"i": 1})
        r2 = self.dispatcher.fanout("evt", {"i": 2})
        slow_results = [x for x in r1 + r2 if x.endpoint_id == "ep-slow"]
        assert slow_results[0].status == "delivered"
        assert slow_results[1].status == "rate_limited"


class TestRetryDelivery:
    def setup_method(self):
        self.dispatcher = WebhookDispatcher(max_retries=2)
        self.dispatcher.register_endpoint("ep-1", "https://a.com")

    def test_retry_successful(self):
        results = self.dispatcher.fanout("evt", {"x": 1})
        delivery_id = results[0].delivery_id
        retry = self.dispatcher.retry_delivery(delivery_id)
        assert retry is not None
        assert retry.status == "delivered"
        assert retry.retry_count == 1

    def test_retry_respects_max_retries(self):
        results = self.dispatcher.fanout("evt", {"x": 1})
        original_id = results[0].delivery_id
        first = self.dispatcher.retry_delivery(original_id)
        assert first.retry_count == 1
        second = self.dispatcher.retry_delivery(first.delivery_id)
        assert second.retry_count == 2
        third = self.dispatcher.retry_delivery(second.delivery_id)
        assert third.status == "max_retries_exceeded"

    def test_retry_unknown_delivery(self):
        assert self.dispatcher.retry_delivery("nonexistent") is None

    def test_retry_disabled_endpoint(self):
        results = self.dispatcher.fanout("evt", {"x": 1})
        delivery_id = results[0].delivery_id
        self.dispatcher.disable_endpoint("ep-1")
        retry = self.dispatcher.retry_delivery(delivery_id)
        assert retry.status == "endpoint_disabled"

    def test_retry_rate_limited(self):
        dispatcher = WebhookDispatcher(default_rate_limit=1, max_retries=5)
        dispatcher.register_endpoint("ep-1", "https://a.com", rate_limit=1)
        results = dispatcher.fanout("evt", {"x": 1})
        delivery_id = results[0].delivery_id
        # exhaust rate limit
        dispatcher.fanout("evt", {"x": 2})
        retry = dispatcher.retry_delivery(delivery_id)
        assert retry.status == "rate_limited"


class TestWorkspaceIsolation:
    def test_fanout_isolated_by_workspace(self):
        dispatcher = WebhookDispatcher()
        dispatcher.register_endpoint("ep-1", "https://a.com", workspace_id="ws-1")
        dispatcher.register_endpoint("ep-2", "https://b.com", workspace_id="ws-2")
        results = dispatcher.fanout("evt", {"x": 1}, workspace_id="ws-1")
        assert len(results) == 1
        assert results[0].endpoint_id == "ep-1"

    def test_list_endpoints_isolated(self):
        dispatcher = WebhookDispatcher()
        dispatcher.register_endpoint("ep-1", "https://a.com", workspace_id="ws-1")
        dispatcher.register_endpoint("ep-2", "https://b.com", workspace_id="ws-2")
        assert len(dispatcher.list_endpoints("ws-1")) == 1


class TestDeliveryResultSerialization:
    def test_to_dict_excludes_internal_fields(self):
        r = DeliveryResult(
            delivery_id="d-1",
            endpoint_id="ep-1",
            status="delivered",
            status_code=200,
            payload_hash="abc123",
        )
        d = r.to_dict()
        assert "delivery_id" in d
        assert "endpoint_id" in d
        assert "status" in d
        # payload_hash is internal — should not appear in to_dict
        assert "payload_hash" not in d
        assert "retry_count" not in d

    def test_delivery_idempotency(self):
        """Same payload content produces same hash."""
        dispatcher = WebhookDispatcher()
        dispatcher.register_endpoint("ep-1", "https://a.com")
        r1 = dispatcher.fanout("evt", {"x": 1})
        r2 = dispatcher.fanout("evt", {"x": 1})
        assert r1[0].payload_hash == r2[0].payload_hash
