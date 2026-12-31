"""Typed access to the supervisor and query functions. No arbitrary SQL from callers."""

from contextlib import contextmanager
from uuid import UUID

from alpha_research.domain.requests import comparable_research_request
from alpha_research.domain.task_execution import (
    DATABASE_REPORTS, DuplicateResearch, TaskStorageError, current_revision, required_id,
)
from alpha_research.state.fingerprint import canonical_json_bytes
from alpha_research.domain.operations import (
    capacity, launch, models, probes, recovery, schedule, simulations, tasks, workbench, workbench_actions, workbench_reviews,
)
from .task_session import result, task_transaction, worker_identity


class TaskQueries:
    def __init__(self, database):
        self._database = database

    def report(self, area, *, task_id=None, offset=0, limit=50):
        if (area not in DATABASE_REPORTS or type(limit) is not int or not 1 <= limit <= 100
                or type(offset) is not int or not 0 <= offset <= 2**63 - 1):
            raise ValueError("Invalid report or page")
        with task_transaction(self._database, readonly=True) as session:
            return result(session, workbench.workbench_page,
                          area, task_id, offset, limit)

    def diagnostics(self, scope, dataset):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, probes.diagnostic_facts,
                          scope, dataset)

    def browser_page(self, area, task_id, ref, options):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, workbench.browser_page,
                          area, task_id, ref, options)

    def alphas(self, policy, task_id, options):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, workbench_reviews.alpha_browser,
                          policy, task_id, options)

    def operation(self, operation_id):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, workbench_actions.operation_receipt, required_id(operation_id))

    def original(self, operation_id):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, tasks.original_operation, required_id(operation_id)) or None

    def check_registration(self, account_id, project_id, registration):
        """Open the reader snapshot only after the writer owns the admission lock."""
        spec = registration.spec
        operation = spec["operation_id"]
        with task_transaction(self._database, readonly=True) as session:
            if (session.account_id, session.project_id) != (account_id, project_id):
                raise TaskStorageError("TASK_BINDING_NOT_FOUND")
            if result(session, tasks.original_operation, operation):
                # A concurrent replay still goes through admit_research's exact input check.
                return
            existing = _matching_research(session, registration)
            confirmed = spec["admission"].get("confirm_duplicate_of")
            if existing and confirmed != existing:
                raise DuplicateResearch(operation, existing)
            if confirmed and not existing:
                raise TaskStorageError("DUPLICATE_TARGET_CHANGED")

    def disposition(self, task_id, operation_id):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, recovery.disposition_receipt, required_id(task_id), required_id(operation_id))

    def action(self, task_id, action_id):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, tasks.action_receipt, required_id(task_id), required_id(action_id))

    def queue_receipt(self, operation_id):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, launch.queue_receipt, required_id(operation_id))

    def recovery(self, snapshot):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, recovery.recovery_targets, current_revision(snapshot))

    def inspect(self, task_id):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, tasks.task_snapshot, required_id(task_id))

    def detail(self, task_id):
        from .reviews import goal_snapshot
        from alpha_research.domain.research_goal import evaluate_goal

        try:
            with task_transaction(self._database, readonly=True) as session:
                return goal_snapshot(session, required_id(task_id))
        except TaskStorageError:
            # An authorized task may still be readable when qualification facts are unavailable.
            snapshot = self.inspect(task_id)
            if not snapshot.get("goal_criteria"):
                raise
            return dict(snapshot, goal_progress=evaluate_goal(snapshot["goal_criteria"], None))

    def observe(self, task_id, launch_id):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, launch.observe_launch,
                          required_id(task_id), required_id(launch_id))

    def model_totals(self, task_id):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, models.task_model_totals, required_id(task_id))

    def capacity(self):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, capacity.runtime_status)

    def waiting(self):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, launch.waiting_tasks)

    def batches(self, task_id, *, offset=0, limit=50):
        if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 500:
            raise ValueError("Invalid task batch page")
        with task_transaction(self._database, readonly=True) as session:
            return result(session, schedule.task_batches,
                          required_id(task_id), offset, limit)


def _matching_research(session, registration):
    """Newest visible root only. Compare the frozen request and roles, never a mutable label."""
    request = comparable_research_request(registration.request)
    roles = registration.spec["admission"]["input"]["roles"]
    options = dict(kind=request.get("mode", request["workflow"]), owner="all",
                   sort="created_at", direction="desc", page=1, page_size=100)
    while True:
        page = result(session, workbench.browser_page, "tasks", None, None, options)
        if page["page"] != options["page"] or not page["items"] and page["total"]:
            raise TaskStorageError("EVIDENCE_UNAVAILABLE")
        for row in page["items"]:
            if row["task_kind"] != "research" or row["slots"] != registration.spec["slots"]:
                continue
            if comparable_research_request(row["request"]) != request:
                continue
            prior = result(session, tasks.original_operation, row["operation_id"])
            if prior.get("task_id") != row["task_id"]:
                raise TaskStorageError("EVIDENCE_UNAVAILABLE")
            original = (prior.get("admission") or {}).get("input") or {}
            # A legacy task without model evidence cannot establish a different selection.
            if not original.get("roles") or original["roles"] == roles:
                return row["task_id"]
        if page["page"] >= page["total_pages"]:
            return None
        options["page"] += 1


class TaskSupervisorStore:
    """Each mutation returns a fresh snapshot only after commit. A lease is never included in it."""

    def __init__(self, database, *, control=None, check_registration=None):
        self._database = database
        self._control = control
        self._check_registration = check_registration
        self._owner = None

    @contextmanager
    def runtime(self, runtime_id):
        with self._database.owner() as holder:
            with task_transaction(holder) as session:
                epoch = result(session, launch.bind_runtime, required_id(runtime_id))
            self._owner = holder, epoch
            try:
                yield epoch
            finally:
                self._owner = None

    def delivery_revoked(self, *, epoch=None):
        """A replacement holder on the same store cannot revive an earlier turn."""
        owner = self._owner
        return owner is None or owner[0].revoked or (epoch is not None and owner[1] != epoch)

    def _held(self):
        owner = self._owner
        if owner is None or owner[0].revoked:
            raise TaskStorageError("ACCOUNT_RUNTIME_LOST")
        return owner[0]

    def confirm(self, snapshot, lease, *, runtime_id, runtime_epoch):
        with task_transaction(self._held()) as session:
            return result(session, launch.confirm_launch, snapshot["task_id"], snapshot["launch_id"],
                          runtime_id, runtime_epoch, lease)

    def approve_submission(self, grant, attempt, runtime_id):
        from .simulations import submission_reference
        with task_transaction(self._held()) as session:
            return result(session, simulations.mark_group, worker_identity(grant, runtime_id=runtime_id),
                          submission_reference(attempt))

    def inputs(self, grant):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, launch.worker_input, worker_identity(grant))

    def control_queue(self, command, operation_id, expected=None):
        if self._control is None:
            raise TaskStorageError("DATABASE_ACCESS_DENIED")
        if command != "pause" and (type(expected) is not int or expected < 0):
            raise TaskStorageError("PRECONDITION_REQUIRED")
        with task_transaction(self._control()) as session:
            return result(session, launch.control_queue, operation_id, command, expected)

    def rename(self, snapshot, name):
        return self._transition(snapshot, tasks.rename_task, name)

    def register(self, admission):
        with task_transaction(self._database) as session:
            if "admission" in admission.spec:
                if self._check_registration is None:
                    raise TaskStorageError("DATABASE_ACCESS_DENIED")
                identity = (session.account_id, session.project_id)
                self._check_registration(*identity, admission)
            return result(session, tasks.admit_research,
                          admission.spec, canonical_json_bytes(admission.request),
                          canonical_json_bytes(admission.configuration), canonical_json_bytes(admission.policy))

    def _transition(self, snapshot, operation, *values):
        expected = current_revision(snapshot)
        pinned = operation in (launch.claim_launch, launch.prepare_launch, launch.close_launch, launch.advance_session)
        with task_transaction(self._held() if pinned else self._database) as session:
            return result(session, operation, expected, *values)

    def requeue(self, snapshot, *, command, target=None, action_id=None):
        if not action_id:
            raise TaskStorageError("PRECONDITION_REQUIRED")
        expected = dict(current_revision(snapshot), action_id=action_id)
        if snapshot.get("replay_only"):
            expected["replay_only"] = True
        if command in ("batch", "prestudy"):
            if not isinstance(target, dict) or not target.get("batch_id"):
                raise TaskStorageError("PRECONDITION_REQUIRED")
            expected["authorization"] = target
            target = required_id(target["batch_id"])
        with task_transaction(self._database) as session:
            return result(session, tasks.requeue_task, expected, required_id(command), target)

    def claim(self, snapshot, *, runtime_id, runtime_epoch, lease):
        if not isinstance(lease, UUID) or type(runtime_epoch) is not int or runtime_epoch < 1:
            raise ValueError("Invalid Runtime lease")
        return self._transition(snapshot, launch.claim_launch,
                                required_id(runtime_id), runtime_epoch, lease)

    def prepare(self, snapshot, lease, *, process_id):
        if type(process_id) is not int or process_id < 1:
            raise ValueError("Missing process ID")
        return self._transition(snapshot, launch.prepare_launch,
                                lease, process_id)

    def _session(self, snapshot, lease, state, outcome=None):
        return self._transition(snapshot, launch.advance_session,
                                lease, state, outcome)

    def activate(self, snapshot, lease):
        return self._session(snapshot, lease, "running")

    def drain(self, snapshot, lease):
        return self._session(snapshot, lease, "draining")

    def finish(self, snapshot, lease, *, status, reason, unresolved_refs):
        if (status not in {"completed", "partial", "failed", "blocked", "unresolved", "stopped"}
                or not isinstance(unresolved_refs, (list, tuple))):
            raise ValueError("Invalid session outcome")
        body = {"execution_id": snapshot["execution_id"], "status": status, "reason": required_id(reason),
                "unresolved_refs": [required_id(ref) for ref in unresolved_refs]}
        return self._session(snapshot, lease, status, canonical_json_bytes(body))

    def stop(self, snapshot, *, reason):
        return self._transition(snapshot, launch.stop_task, required_id(reason))

    def close(self, snapshot, lease, *, receipt):
        expected = {"task_id", "launch_id", "runtime_id", "runtime_epoch", "process_id", "kind", "reason"}
        if not isinstance(receipt, dict) or receipt.get("kind") not in {"launch_exit", "launch_isolation"}:
            raise ValueError("Missing process receipt")
        exit_record = receipt["kind"] == "launch_exit"
        if (set(receipt) != expected | {"exit_code" if exit_record else "fence_id"}
                or (exit_record and type(receipt["exit_code"]) is not int)
                or type(receipt["runtime_epoch"]) is not int
                or (receipt["process_id"] is not None and type(receipt["process_id"]) is not int)):
            raise ValueError("Invalid process receipt")
        if not exit_record:
            required_id(receipt["fence_id"])
        required_id(receipt["reason"])
        return self._transition(snapshot, launch.close_launch,
                                lease, canonical_json_bytes(receipt))
