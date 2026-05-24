"""Tests for workflow compensation and downstream blocking after partial rollback."""

import importlib.util
import os
import pytest
import logging

# Load workflow.py directly without going through __init__.py
_wf_path = os.path.join(os.path.dirname(__file__), "..", "src", "orchestrator", "workflow.py")
_spec = importlib.util.spec_from_file_location("workflow", _wf_path)
wf_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(wf_mod)

WorkflowManager = wf_mod.WorkflowManager
WorkflowStep = wf_mod.WorkflowStep
StepStatus = wf_mod.StepStatus
WorkflowStatus = wf_mod.WorkflowStatus
CompensatingActionError = wf_mod.CompensatingActionError


def _make_step(name, handler=None, compensate=None):
    return WorkflowStep(
        name=name,
        handler=handler or (lambda: None),
        compensate=compensate,
    )


class TestCompensationOnStepFailure:

    def test_compensate_completed_steps_on_failure(self):
        wm = WorkflowManager()
        wf = wm.create_workflow("rollback-test")
        call_log = []
        step1 = _make_step("step1", handler=lambda: call_log.append("step1"), compensate=lambda: call_log.append("undo-step1"))
        step2 = _make_step("step2", handler=lambda: call_log.append("step2"), compensate=lambda: call_log.append("undo-step2"))
        step3 = _make_step("step3", handler=lambda: (_ for _ in ()).throw(RuntimeError("boom")), compensate=lambda: call_log.append("undo-step3"))
        wf.add_step(step1).add_step(step2).add_step(step3)
        result = wm.execute_workflow(wf.id)
        assert result is False
        assert call_log == ["step1", "step2", "undo-step2", "undo-step1"]
        assert step3.status == StepStatus.FAILED
        assert step1.status == StepStatus.COMPENSATED
        assert step2.status == StepStatus.COMPENSATED
        assert wf.status == WorkflowStatus.COMPENSATED

    def test_partial_compensation_when_handler_fails(self):
        wm = WorkflowManager()
        wf = wm.create_workflow("partial-rollback")
        step1 = _make_step("s1", handler=lambda: None, compensate=lambda: (_ for _ in ()).throw(RuntimeError("undo-fail")))
        step2 = _make_step("s2", handler=lambda: (_ for _ in ()).throw(RuntimeError("fail")))
        wf.add_step(step1).add_step(step2)
        with pytest.raises(CompensatingActionError):
            wm.execute_workflow(wf.id)
        assert wf.status == WorkflowStatus.PARTIALLY_COMPENSATED
        assert step1.status == StepStatus.FAILED

    def test_no_compensation_needed_when_first_step_fails(self):
        wm = WorkflowManager()
        wf = wm.create_workflow("first-fail")
        step1 = _make_step("s1", handler=lambda: (_ for _ in ()).throw(RuntimeError("nope")))
        wf.add_step(step1)
        result = wm.execute_workflow(wf.id)
        assert result is False
        assert wf.status == WorkflowStatus.COMPENSATED


class TestDownstreamBlocking:

    def test_remaining_steps_skipped_after_failure(self):
        wm = WorkflowManager()
        wf = wm.create_workflow("block-downstream")
        executed = []
        step1 = _make_step("s1", handler=lambda: executed.append("s1"), compensate=lambda: None)
        step2 = _make_step("s2", handler=lambda: (_ for _ in ()).throw(RuntimeError("fail")))
        step3 = _make_step("s3", handler=lambda: executed.append("s3"))
        step4 = _make_step("s4", handler=lambda: executed.append("s4"))
        wf.add_step(step1).add_step(step2).add_step(step3).add_step(step4)
        wm.execute_workflow(wf.id)
        assert "s3" not in executed
        assert "s4" not in executed
        assert step3.status == StepStatus.SKIPPED
        assert step4.status == StepStatus.SKIPPED

    def test_workflow_is_blocked_flag(self):
        wm = WorkflowManager()
        wf = wm.create_workflow("block-flag")
        step1 = _make_step("s1", handler=lambda: None, compensate=lambda: None)
        step2 = _make_step("s2", handler=lambda: (_ for _ in ()).throw(RuntimeError("boom")))
        wf.add_step(step1).add_step(step2)
        wm.execute_workflow(wf.id)
        assert wf.is_blocked is True


class TestCompensationLog:

    def test_log_entries_on_full_compensation(self):
        wm = WorkflowManager()
        wf = wm.create_workflow("log-test")
        step1 = _make_step("s1", handler=lambda: None, compensate=lambda: None)
        step2 = _make_step("s2", handler=lambda: None, compensate=lambda: None)
        step3 = _make_step("s3", handler=lambda: (_ for _ in ()).throw(RuntimeError("fail")))
        wf.add_step(step1).add_step(step2).add_step(step3)
        wm.execute_workflow(wf.id)
        log = wf.compensation_log
        assert len(log) == 2
        assert log[0]["step_name"] == "s2"
        assert log[1]["step_name"] == "s1"
        assert all(e["success"] for e in log)

    def test_log_records_failure_detail(self):
        wm = WorkflowManager()
        wf = wm.create_workflow("log-fail")
        step1 = _make_step("s1", handler=lambda: None,
                           compensate=lambda: (_ for _ in ()).throw(RuntimeError("undo-broke")))
        step2 = _make_step("s2", handler=lambda: (_ for _ in ()).throw(RuntimeError("boom")))
        wf.add_step(step1).add_step(step2)
        with pytest.raises(CompensatingActionError):
            wm.execute_workflow(wf.id)
        log = wf.compensation_log
        assert len(log) == 1
        assert log[0]["success"] is False
        assert "undo-broke" in log[0]["detail"]


class TestValidationBeforeExecution:

    def test_warns_on_missing_compensation_handlers(self, caplog):
        wm = WorkflowManager()
        wf = wm.create_workflow("no-compensate")
        step1 = _make_step("s1", handler=lambda: None, compensate=None)
        step2 = _make_step("s2", handler=lambda: (_ for _ in ()).throw(RuntimeError("boom")))
        wf.add_step(step1).add_step(step2)
        with caplog.at_level(logging.WARNING):
            wm.execute_workflow(wf.id)
        assert any("incomplete compensation coverage" in r.message for r in caplog.records)


class TestSuccessfulWorkflow:

    def test_all_steps_complete(self):
        wm = WorkflowManager()
        wf = wm.create_workflow("happy-path")
        results = []
        for i in range(4):
            wf.add_step(_make_step(f"s{i}", handler=lambda idx=i: results.append(idx)))
        assert wm.execute_workflow(wf.id) is True
        assert wf.status == WorkflowStatus.COMPLETED
        assert results == [0, 1, 2, 3]
        assert wf.is_blocked is False
