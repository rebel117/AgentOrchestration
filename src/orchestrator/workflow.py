"""Workflow Manager — Defines and executes multi-step agent workflows."""

import logging
from enum import Enum
from typing import Any, Callable, Dict, List, Optional, Set, Tuple
from uuid import uuid4

from src.common.errors import AgentOrchestratorError

logger = logging.getLogger(__name__)


class StepStatus(Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    SKIPPED = "skipped"


class BranchOutputNamespaceError(AgentOrchestratorError):
    """Raised when parallel branches produce colliding output namespaces."""

    def __init__(self, branch_id: str, namespace: str, existing_branch: str):
        self.branch_id = branch_id
        self.namespace = namespace
        self.existing_branch = existing_branch
        super().__init__(
            f"Branch '{branch_id}' outputs to namespace '{namespace}' which is "
            f"already claimed by branch '{existing_branch}'"
        )


class WorkflowStep:
    def __init__(self, name: str, handler: Callable, retries: int = 0, timeout: int = 300):
        self.id = str(uuid4())
        self.name = name
        self.handler = handler
        self.retries = retries
        self.timeout = timeout
        self.status = StepStatus.PENDING
        self.result: Any = None
        self.error: Optional[str] = None


class BranchDefinition:
    """Represents a parallel branch within a workflow."""

    def __init__(
        self,
        branch_id: str,
        steps: List[WorkflowStep],
        output_namespace: str,
    ):
        self.branch_id = branch_id
        self.steps = steps
        self.output_namespace = output_namespace


class JoinPoint:
    """Represents a point where parallel branches converge."""

    def __init__(
        self,
        join_id: str,
        branch_ids: List[str],
        handler: Optional[Callable] = None,
        timeout: int = 600,
    ):
        self.join_id = join_id
        self.branch_ids = branch_ids
        self.handler = handler
        self.timeout = timeout
        self.status = StepStatus.PENDING
        self.result: Any = None
        self.error: Optional[str] = None


class Workflow:
    def __init__(self, name: str, description: str = ""):
        self.id = str(uuid4())
        self.name = name
        self.description = description
        self.steps: List[WorkflowStep] = []
        self._step_map: Dict[str, WorkflowStep] = {}
        self.status = StepStatus.PENDING
        self._branches: Dict[str, BranchDefinition] = {}
        self._join_points: Dict[str, JoinPoint] = {}
        self._branch_output_namespaces: Dict[str, str] = {}

    def add_step(self, step: WorkflowStep) -> "Workflow":
        self.steps.append(step)
        self._step_map[step.id] = step
        return self

    def get_step(self, step_id: str) -> Optional[WorkflowStep]:
        return self._step_map.get(step_id)

    def add_branch(self, branch: BranchDefinition) -> "Workflow":
        """Register a parallel branch, validating its output namespace uniqueness."""
        ns = branch.output_namespace
        for existing_id, existing_ns in self._branch_output_namespaces.items():
            if self._namespaces_collide(ns, existing_ns):
                raise BranchOutputNamespaceError(
                    branch.branch_id, ns, existing_id
                )
        self._branches[branch.branch_id] = branch
        self._branch_output_namespaces[branch.branch_id] = ns
        logger.debug(f"Registered branch '{branch.branch_id}' with namespace '{ns}'")
        return self

    def add_join_point(self, join: JoinPoint) -> "Workflow":
        """Register a join point that waits on named branches."""
        missing = [bid for bid in join.branch_ids if bid not in self._branches]
        if missing:
            raise ValueError(
                f"Join point '{join.join_id}' references unknown branches: {missing}"
            )
        self._join_points[join.join_id] = join
        logger.debug(f"Registered join point '{join.join_id}' for branches {join.branch_ids}")
        return self

    def get_branch(self, branch_id: str) -> Optional[BranchDefinition]:
        return self._branches.get(branch_id)

    def get_join_point(self, join_id: str) -> Optional[JoinPoint]:
        return self._join_points.get(join_id)

    def validate_graph(self) -> List[str]:
        """Validate the entire workflow graph before execution.

        Returns a list of problems found. An empty list means the graph is valid.
        """
        problems: List[str] = []

        # 1. Check branch namespace uniqueness (again, in case of mutations)
        seen_ns: Dict[str, str] = {}
        for bid, ns in self._branch_output_namespaces.items():
            for existing_bid, existing_ns in seen_ns.items():
                if self._namespaces_collide(ns, existing_ns):
                    problems.append(
                        f"Branches '{bid}' and '{existing_bid}' have colliding "
                        f"output namespaces: '{ns}' vs '{existing_ns}'"
                    )
            seen_ns[bid] = ns

        # 2. Every branch referenced by a join must exist
        for jid, join in self._join_points.items():
            for bid in join.branch_ids:
                if bid not in self._branches:
                    problems.append(
                        f"Join point '{jid}' references non-existent branch '{bid}'"
                    )

        # 3. Every branch must be consumed by at least one join
        branches_with_joins: Set[str] = set()
        for join in self._join_points.values():
            branches_with_joins.update(join.branch_ids)
        for bid in self._branches:
            if bid not in branches_with_joins:
                problems.append(
                    f"Branch '{bid}' is not consumed by any join point"
                )

        return problems

    @staticmethod
    def _namespaces_collide(ns_a: str, ns_b: str) -> bool:
        """Two namespaces collide if one is a prefix of the other.

        For example 'results' and 'results.extra' collide, because the
        child namespace would shadow the parent.
        """
        if ns_a == ns_b:
            return True
        shorter, longer = (ns_a, ns_b) if len(ns_a) <= len(ns_b) else (ns_b, ns_a)
        return longer.startswith(shorter + ".")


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

    def execute_workflow(self, workflow_id: str) -> bool:
        workflow = self._workflows.get(workflow_id)
        if not workflow:
            return False

        # Validate graph before running anything
        problems = workflow.validate_graph()
        if problems:
            logger.error(
                "Workflow '%s' has graph validation errors: %s",
                workflow.name,
                problems,
            )
            workflow.status = StepStatus.FAILED
            return False

        workflow.status = StepStatus.RUNNING

        # Execute linear steps
        for step in workflow.steps:
            step.status = StepStatus.RUNNING
            try:
                result = step.handler()
                step.result = result
                step.status = StepStatus.COMPLETED
            except Exception as e:
                step.error = str(e)
                step.status = StepStatus.FAILED
                workflow.status = StepStatus.FAILED
                return False

        # Execute branch steps (sequentially in this simple runtime —
        # parallel execution is a scheduler concern)
        branch_results: Dict[str, Dict[str, Any]] = {}
        for branch_id, branch in workflow._branches.items():
            ns = branch.output_namespace
            branch_results[branch_id] = {"namespace": ns, "outputs": {}}
            for step in branch.steps:
                step.status = StepStatus.RUNNING
                try:
                    result = step.handler()
                    step.result = result
                    step.status = StepStatus.COMPLETED
                    branch_results[branch_id]["outputs"][step.name] = result
                except Exception as e:
                    step.error = str(e)
                    step.status = StepStatus.FAILED
                    logger.error(
                        "Branch '%s' step '%s' failed: %s",
                        branch_id, step.name, e,
                    )
                    workflow.status = StepStatus.FAILED
                    return False

        # Execute join points
        for join_id, join in workflow._join_points.items():
            join.status = StepStatus.RUNNING
            try:
                if join.handler:
                    result = join.handler(branch_results)
                else:
                    # Default merge: collect all outputs keyed by namespace
                    result = {}
                    for bid in join.branch_ids:
                        ns = branch_results[bid]["namespace"]
                        result[ns] = branch_results[bid]["outputs"]
                join.result = result
                join.status = StepStatus.COMPLETED
                logger.info("Join point '%s' completed", join_id)
            except Exception as e:
                join.error = str(e)
                join.status = StepStatus.FAILED
                workflow.status = StepStatus.FAILED
                logger.error("Join point '%s' failed: %s", join_id, e)
                return False

        workflow.status = StepStatus.COMPLETED
        return True
