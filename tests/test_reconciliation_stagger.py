"""Tests for ReconciliationScheduler stagger guard — covers #3288."""

import time
import pytest
from src.orchestrator.scheduler import ReconciliationScheduler


class TestReconciliationStagger:
    """Deterministic tests for the stagger guard at cluster startup."""

    def test_reconcile_rejected_before_startup(self):
        """Reconciliation must be rejected if the node hasn't finished startup."""
        rs = ReconciliationScheduler(node_id="node-B", base_interval=60.0)
        result = rs.reconcile(now=time.time())
        assert result["accepted"] is False
        assert "startup" in result["reason"]

    def test_can_reconcile_false_before_startup(self):
        """can_reconcile must return False before startup is marked."""
        rs = ReconciliationScheduler(node_id="node-C")
        assert rs.can_reconcile() is False

    def test_first_reconcile_deferred_by_jitter(self):
        """Right after startup, reconcile should be deferred if within jitter window.

        We use a node_id whose jitter offset is positive, and verify the
        first call right at startup time is rejected while a call after the
        jitter window is accepted.
        """
        rs = ReconciliationScheduler(
            node_id="node-A", base_interval=60.0, stagger_window=10.0,
        )
        rs.mark_started()
        startup = rs._startup_time
        jitter = rs._jitter_offset

        # At startup time: still inside jitter window
        r0 = rs.reconcile(now=startup)
        assert r0["accepted"] is False

        # After jitter window passes: should be accepted
        r1 = rs.reconcile(now=startup + jitter + 0.01)
        assert r1["accepted"] is True
        assert r1["generation"] == 1

    def test_can_reconcile_after_jitter_window(self):
        """can_reconcile should return True once the jitter window has passed."""
        rs = ReconciliationScheduler(node_id="node-D", base_interval=60.0, stagger_window=5.0)
        rs.mark_started()
        # Jump past the jitter window
        future = rs._startup_time + rs._jitter_offset + 1.0
        assert rs.can_reconcile(now=future) is True

    def test_monotonic_generation(self):
        """Generation counter must increase monotonically across accepted reconciles."""
        rs = ReconciliationScheduler(node_id="node-E", base_interval=10.0, stagger_window=2.0)
        rs.mark_started()
        # First reconcile after jitter
        t1 = rs._startup_time + rs._jitter_offset + 0.1
        r1 = rs.reconcile(now=t1)
        assert r1["accepted"] is True
        # Second reconcile after full interval
        t2 = t1 + rs.base_interval + 1.0
        r2 = rs.reconcile(now=t2)
        assert r2["accepted"] is True
        assert r2["generation"] > r1["generation"]

    def test_duplicate_reconcile_within_interval_rejected(self):
        """A second reconcile within the same interval must be rejected."""
        rs = ReconciliationScheduler(node_id="node-F", base_interval=60.0, stagger_window=5.0)
        rs.mark_started()
        t = rs._startup_time + rs._jitter_offset + 0.1
        r1 = rs.reconcile(now=t)
        assert r1["accepted"] is True
        # Try again immediately
        r2 = rs.reconcile(now=t + 0.5)
        assert r2["accepted"] is False

    def test_stagger_offsets_differ_across_nodes(self):
        """Different node IDs must produce different jitter offsets."""
        rs_a = ReconciliationScheduler(node_id="node-alpha", base_interval=60.0, stagger_window=20.0)
        rs_b = ReconciliationScheduler(node_id="node-beta", base_interval=60.0, stagger_window=20.0)
        assert rs_a._jitter_offset != rs_b._jitter_offset

    def test_audit_records_bounded(self):
        """Audit log must never exceed MAX_AUDIT_RECORDS."""
        rs = ReconciliationScheduler(node_id="node-G", base_interval=1.0, stagger_window=0.1)
        rs.mark_started()
        t = rs._startup_time + rs._jitter_offset + 0.1
        for i in range(300):
            rs.reconcile(now=t + i * 2.0)
        audit = rs.get_audit_log(limit=10000)
        assert len(audit) <= rs.MAX_AUDIT_RECORDS

    def test_audit_record_has_no_private_data(self):
        """Audit records must not expose task payloads or private runtime data."""
        rs = ReconciliationScheduler(node_id="node-H", base_interval=10.0, stagger_window=2.0)
        rs.mark_started()
        t = rs._startup_time + rs._jitter_offset + 0.1
        rs.reconcile(now=t)
        audit = rs.get_audit_log()
        for rec in audit:
            for forbidden in ("payload", "token", "secret", "body", "headers"):
                assert forbidden not in str(rec).lower()

    def test_mark_started_is_idempotent(self):
        """Calling mark_started multiple times must not cause issues."""
        rs = ReconciliationScheduler(node_id="node-I")
        rs.mark_started()
        rs.mark_started()
        rs.mark_started()
        future = rs._startup_time + rs._jitter_offset + 1.0
        assert rs.can_reconcile(now=future) is True

    def test_scanned_queues_in_result(self):
        """Reconcile result should list scanned queues."""
        rs = ReconciliationScheduler(node_id="node-J", base_interval=10.0, stagger_window=2.0)
        rs.mark_started()
        t = rs._startup_time + rs._jitter_offset + 0.1
        result = rs.reconcile(queues_to_scan=["default", "priority"], now=t)
        assert result["accepted"] is True
        assert len(result["scanned"]) == 2
        queues_in_result = [s["queue"] for s in result["scanned"]]
        assert "default" in queues_in_result
        assert "priority" in queues_in_result

    def test_reconcile_after_valid_interval_succeeds(self):
        """After waiting the full interval, another reconcile should succeed."""
        rs = ReconciliationScheduler(node_id="node-K", base_interval=10.0, stagger_window=2.0)
        rs.mark_started()
        t1 = rs._startup_time + rs._jitter_offset + 0.1
        r1 = rs.reconcile(now=t1)
        assert r1["accepted"] is True
        # After a full interval passes, next one should also succeed
        t2 = t1 + rs.base_interval + 0.1
        r2 = rs.reconcile(now=t2)
        assert r2["accepted"] is True
        assert r2["generation"] > r1["generation"]

    def test_audit_log_captures_deferred_decisions(self):
        """Audit log should contain records for deferred reconciliations."""
        rs = ReconciliationScheduler(node_id="node-L", base_interval=60.0, stagger_window=10.0)
        rs.mark_started()
        # Attempt before jitter window
        rs.reconcile(now=rs._startup_time)
        audit = rs.get_audit_log()
        actions = [r["action"] for r in audit]
        assert "rejected" in actions or "deferred" in actions
