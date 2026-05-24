"""Workflow Manager — Defines and executes multi-step agent workflows with compensating actions."""

from enum import Enum
from typing import Any, Callable, Dict, List, Optional
from uuid import uuid4
import logging

logger = logging.getLogger(__name__)


class StepStatus(Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    SKIPPED = "skipped"
    COMPENSATING = "compensating"
    COMPENSATED = "compensated"


class WorkflowStatus(Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    COMPENSATING = "compensating"
    COMPENSATED = "compensated"
    PARTIALLY_COMPENSATED = "partially_compensated"


class WorkflowStep:
    def __init__(self, name: str, handler: Callable, retries: int = 0, timeout: int = 300,
                 compensate: Optional[Callable] = None):
        self.id = str(uuid4())
        self.name = name
        self.handler = handler
        self.retries = retries
        self.timeout = timeout
        self.status = StepStatus.PENDING
        self.result: Any = None
        self.error: Optional[str] = None
        self.compensate_handler = compensate


class Workflow:
    def __init__(self, name: str, description: str = ""):
        self.id = str(uuid4())
        self.name = name
        self.description = description
        self.steps: List[WorkflowStep] = []
        self._step_map: Dict[str, WorkflowStep] = {}
        self.status = WorkflowStatus.PENDING
        self._blocked = False
        self._compensation_log: List[Dict[str, Any]] = []

    def add_step(self, step: WorkflowStep) -> "Workflow":
        self.steps.append(step)
        self._step_map[step.id] = step
        return self

    def get_step(self, step_id: str) -> Optional[WorkflowStep]:
        return self._step_map.get(step_id)

    @property
    def is_blocked(self) -> bool:
        return self._blocked

    def block_downstream(self, reason: str) -> None:
        self._blocked = True
        logger.warning(f"Workflow {self.id} blocked: {reason}")

    def unblock(self) -> None:
        self._blocked = False

    @property
    def compensation_log(self) -> List[Dict[str, Any]]:
        return list(self._compensation_log)

    def _log_compensation(self, step_name: str, step_id: str, success: bool, detail: str = ""):
        self._compensation_log.append({
            "step_name": step_name,
            "step_id": step_id,
            "success": success,
            "detail": detail,
        })


class CompensatingActionError(Exception):
    """Raised when a compensating action cannot fully roll back a partial workflow."""
    def __init__(self, message: str, workflow_id: str, uncompensated_steps: List[str]):
        super().__init__(message)
        self.workflow_id = workflow_id
        self.uncompensated_steps = uncompensated_steps


class WorkflowManager:
    def __init__(self):
        self._workflows: Dict[str, Workflow] = {}

    def create_workflow(self, name: str, description: str = "") -> Workflow:
        workflow = Workflow(name, description)
        self._workflows[workflow.id] = workflow
        return workflow

    def get_workflow(self, workflow_id: str) -> Optional[Workflow]:
        return self._workflows.get(workflow_id)

    def list_workflows(self) -> List[Workflow]:
        return list(self._workflows.values())

    def delete_workflow(self, workflow_id: str) -> bool:
        return self._workflows.pop(workflow_id, None) is not None

    def _validate_compensation_coverage(self, workflow: Workflow) -> Optional[str]:
        """Check that all steps have compensation handlers where the workflow
        requires safe rollback. Returns a message if coverage is incomplete."""
        for step in workflow.steps:
            if step.compensate_handler is None:
                return f"Step '{step.name}' (id={step.id}) lacks a compensate handler"
        return None

    def execute_workflow(self, workflow_id: str) -> bool:
        workflow = self._workflows.get(workflow_id)
        if not workflow:
            return False

        # Validate compensation coverage before execution starts
        gap = self._validate_compensation_coverage(workflow)
        if gap:
            logger.warning(f"Workflow {workflow_id} has incomplete compensation coverage: {gap}")

        workflow.status = WorkflowStatus.RUNNING
        completed_steps: List[WorkflowStep] = []

        for i, step in enumerate(workflow.steps):
            # Block downstream if partial rollback has happened
            if workflow.is_blocked:
                logger.info(f"Workflow {workflow_id} blocked — skipping remaining steps from '{step.name}'")
                step.status = StepStatus.SKIPPED
                for remaining in workflow.steps[i:]:
                    if remaining.status == StepStatus.PENDING:
                        remaining.status = StepStatus.SKIPPED
                break

            step.status = StepStatus.RUNNING
            try:
                result = step.handler()
                step.result = result
                step.status = StepStatus.COMPLETED
                completed_steps.append(step)
            except Exception as e:
                step.error = str(e)
                step.status = StepStatus.FAILED
                logger.error(f"Workflow {workflow_id} step '{step.name}' failed: {e}")

                # Run compensating actions for all completed steps in reverse order
                self._compensate(workflow, completed_steps)

                if workflow.status == WorkflowStatus.COMPENSATED:
                    workflow.block_downstream(f"Compensation complete after step '{step.name}' failure")
                else:
                    workflow.status = WorkflowStatus.PARTIALLY_COMPENSATED
                    workflow.block_downstream(
                        f"Partial compensation after step '{step.name}' failure"
                    )

                # Mark remaining pending steps as skipped
                for remaining in workflow.steps[i + 1:]:
                    if remaining.status == StepStatus.PENDING:
                        remaining.status = StepStatus.SKIPPED

                return False

        if not workflow.is_blocked:
            workflow.status = WorkflowStatus.COMPLETED
        return True

    def _compensate(self, workflow: Workflow, completed_steps: List[WorkflowStep]) -> None:
        """Run compensate handlers for completed steps in reverse order."""
        workflow.status = WorkflowStatus.COMPENSATING
        all_ok = True
        failed_steps = []

        for step in reversed(completed_steps):
            step.status = StepStatus.COMPENSATING
            if step.compensate_handler is not None:
                try:
                    step.compensate_handler()
                    step.status = StepStatus.COMPENSATED
                    workflow._log_compensation(step.name, step.id, True)
                    logger.info(f"Compensated step '{step.name}' in workflow {workflow.id}")
                except Exception as e:
                    step.status = StepStatus.FAILED
                    all_ok = False
                    failed_steps.append(step.name)
                    workflow._log_compensation(step.name, step.id, False, str(e))
                    logger.error(f"Compensation failed for step '{step.name}': {e}")
            else:
                # No compensation handler — cannot undo, just mark
                step.status = StepStatus.COMPENSATED
                workflow._log_compensation(step.name, step.id, True, "no handler — no-op")

        if all_ok:
            workflow.status = WorkflowStatus.COMPENSATED
        else:
            workflow.status = WorkflowStatus.PARTIALLY_COMPENSATED
            raise CompensatingActionError(
                f"Could not compensate steps: {failed_steps}",
                workflow.id,
                failed_steps,
            )
