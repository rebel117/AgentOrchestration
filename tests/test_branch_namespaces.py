import pytest

from src.orchestrator.workflow import (
    BranchDefinition,
    BranchOutputNamespaceError,
    JoinPoint,
    StepStatus,
    Workflow,
    WorkflowManager,
    WorkflowStep,
)


class TestBranchNamespaceCollision:
    """Tests for detecting namespace collisions between parallel branches."""

    def test_exact_duplicate_namespace_rejected(self):
        wf = Workflow("test-wf")
        branch_a = BranchDefinition("a", [], output_namespace="results")
        branch_b = BranchDefinition("b", [], output_namespace="results")
        wf.add_branch(branch_a)
        with pytest.raises(BranchOutputNamespaceError) as exc_info:
            wf.add_branch(branch_b)
        assert "a" in str(exc_info.value)
        assert "results" in str(exc_info.value)

    def test_parent_child_namespace_collision(self):
        """'results' and 'results.extra' should collide."""
        wf = Workflow("test-wf")
        branch_a = BranchDefinition("a", [], output_namespace="results")
        branch_b = BranchDefinition("b", [], output_namespace="results.extra")
        wf.add_branch(branch_a)
        with pytest.raises(BranchOutputNamespaceError):
            wf.add_branch(branch_b)

    def test_child_parent_namespace_collision(self):
        """'results.extra' and 'results' — order reversed."""
        wf = Workflow("test-wf")
        branch_a = BranchDefinition("a", [], output_namespace="results.extra")
        branch_b = BranchDefinition("b", [], output_namespace="results")
        wf.add_branch(branch_a)
        with pytest.raises(BranchOutputNamespaceError):
            wf.add_branch(branch_b)

    def test_unrelated_namespaces_ok(self):
        """'results.a' and 'results.b' are fine — siblings, not parent/child."""
        wf = Workflow("test-wf")
        branch_a = BranchDefinition("a", [], output_namespace="results.a")
        branch_b = BranchDefinition("b", [], output_namespace="results.b")
        wf.add_branch(branch_a)
        wf.add_branch(branch_b)  # should not raise

    def test_completely_different_namespaces_ok(self):
        wf = Workflow("test-wf")
        branch_a = BranchDefinition("a", [], output_namespace="metrics")
        branch_b = BranchDefinition("b", [], output_namespace="artifacts")
        wf.add_branch(branch_a)
        wf.add_branch(branch_b)

    def test_deep_nested_collision(self):
        """'a.b.c' and 'a.b' collide."""
        wf = Workflow("test-wf")
        wf.add_branch(BranchDefinition("x", [], output_namespace="a.b"))
        with pytest.raises(BranchOutputNamespaceError):
            wf.add_branch(BranchDefinition("y", [], output_namespace="a.b.c"))


class TestJoinPointValidation:
    """Tests for join point registration and validation."""

    def test_join_references_unknown_branch(self):
        wf = Workflow("test-wf")
        wf.add_branch(BranchDefinition("b1", [], output_namespace="out1"))
        join = JoinPoint("j1", branch_ids=["b1", "nonexistent"])
        with pytest.raises(ValueError, match="nonexistent"):
            wf.add_join_point(join)

    def test_valid_join_on_existing_branches(self):
        wf = Workflow("test-wf")
        wf.add_branch(BranchDefinition("b1", [], output_namespace="out1"))
        wf.add_branch(BranchDefinition("b2", [], output_namespace="out2"))
        join = JoinPoint("j1", branch_ids=["b1", "b2"])
        wf.add_join_point(join)
        assert wf.get_join_point("j1") is join


class TestGraphValidation:
    """Tests for the full graph validation before execution."""

    def test_valid_graph_passes(self):
        wf = Workflow("test-wf")
        wf.add_branch(BranchDefinition("b1", [], output_namespace="out1"))
        wf.add_branch(BranchDefinition("b2", [], output_namespace="out2"))
        wf.add_join_point(JoinPoint("j1", branch_ids=["b1", "b2"]))
        assert wf.validate_graph() == []

    def test_branch_with_no_join_flagged(self):
        wf = Workflow("test-wf")
        wf.add_branch(BranchDefinition("orphan", [], output_namespace="solo"))
        problems = wf.validate_graph()
        assert any("orphan" in p for p in problems)

    def test_namespace_collision_detected_in_validate(self):
        """Even if someone mutates internals, validate catches collisions."""
        wf = Workflow("test-wf")
        wf.add_branch(BranchDefinition("b1", [], output_namespace="results"))
        # Manually inject a collision (simulating an API misuse)
        wf._branch_output_namespaces["b2"] = "results"
        wf._branches["b2"] = BranchDefinition("b2", [], output_namespace="results")
        wf.add_join_point(JoinPoint("j1", branch_ids=["b1", "b2"]))
        problems = wf.validate_graph()
        assert any("colliding" in p for p in problems)


class TestWorkflowExecution:
    """Integration tests for executing workflows with branches and joins."""

    def test_simple_branch_and_join(self):
        wf = Workflow("test-wf")
        step1 = WorkflowStep("step1", handler=lambda: 42)
        step2 = WorkflowStep("step2", handler=lambda: 99)
        wf.add_branch(BranchDefinition("b1", [step1], output_namespace="calc"))
        wf.add_branch(BranchDefinition("b2", [step2], output_namespace="verify"))
        wf.add_join_point(JoinPoint("j1", branch_ids=["b1", "b2"]))

        mgr = WorkflowManager()
        wf_copy = mgr.create_workflow("test-wf")
        # Manually add branches and join to the managed workflow
        wf_copy.add_branch(BranchDefinition("b1", [
            WorkflowStep("step1", handler=lambda: 42)
        ], output_namespace="calc"))
        wf_copy.add_branch(BranchDefinition("b2", [
            WorkflowStep("step2", handler=lambda: 99)
        ], output_namespace="verify"))
        wf_copy.add_join_point(JoinPoint("j1", branch_ids=["b1", "b2"]))

        result = mgr.execute_workflow(wf_copy.id)
        assert result is True
        assert wf_copy.status == StepStatus.COMPLETED
        join = wf_copy.get_join_point("j1")
        assert join.status == StepStatus.COMPLETED
        assert "calc" in join.result
        assert "verify" in join.result

    def test_branch_step_failure_aborts(self):
        mgr = WorkflowManager()
        wf = mgr.create_workflow("test-wf")
        wf.add_branch(BranchDefinition("b1", [
            WorkflowStep("bad", handler=lambda: (_ for _ in ()).throw(RuntimeError("boom")))
        ], output_namespace="out"))
        wf.add_join_point(JoinPoint("j1", branch_ids=["b1"]))

        result = mgr.execute_workflow(wf.id)
        assert result is False
        assert wf.status == StepStatus.FAILED

    def test_namespace_collision_prevents_execution(self):
        """A workflow with colliding namespaces must not execute."""
        mgr = WorkflowManager()
        wf = mgr.create_workflow("test-wf")
        wf.add_branch(BranchDefinition("b1", [], output_namespace="shared"))
        # Force a collision via internal mutation
        wf._branches["b2"] = BranchDefinition("b2", [], output_namespace="shared")
        wf._branch_output_namespaces["b2"] = "shared"
        wf.add_join_point(JoinPoint("j1", branch_ids=["b1", "b2"]))

        result = mgr.execute_workflow(wf.id)
        assert result is False
        assert wf.status == StepStatus.FAILED

    def test_custom_join_handler(self):
        mgr = WorkflowManager()
        wf = mgr.create_workflow("test-wf")
        wf.add_branch(BranchDefinition("b1", [
            WorkflowStep("s1", handler=lambda: "hello")
        ], output_namespace="greet"))
        wf.add_branch(BranchDefinition("b2", [
            WorkflowStep("s2", handler=lambda: "world")
        ], output_namespace="target"))

        def my_join(branch_results):
            parts = []
            for bid in ["b1", "b2"]:
                for val in branch_results[bid]["outputs"].values():
                    parts.append(val)
            return " ".join(parts)

        wf.add_join_point(JoinPoint("j1", branch_ids=["b1", "b2"], handler=my_join))
        result = mgr.execute_workflow(wf.id)
        assert result is True
        assert wf.get_join_point("j1").result == "hello world"
