"""Typed access to the supervisor and query functions. No arbitrary SQL from callers."""

from contextlib import contextmanager
from uuid import UUID

from alpha_research.domain.requests import comparable_research_request
from alpha_research.domain.task_execution import (
    DATABASE_REPORTS, DuplicateResearch, TaskStorageError, current_revision, required_id,
)
from alpha_research.state.fingerprint import canonical_json_bytes, canonical_json_text
from .sql import tasks as sql
from .task_session import result, task_transaction, worker_identity


class TaskQueries:
    def __init__(self, database):
        self._database = database

    def report(self, area, *, task_id=None, offset=0, limit=50):
        if (area not in DATABASE_REPORTS or type(limit) is not int or not 1 <= limit <= 100
                or type(offset) is not int or not 0 <= offset <= 2**63 - 1):
            raise ValueError("Invalid report or page")
        with task_transaction(self._database, readonly=True) as session:
            return result(session, sql.WORKBENCH_PAGE,
                          area, task_id, offset, limit)

    def diagnostics(self, scope, dataset):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, sql.DIAGNOSTIC_FACTS,
                          canonical_json_text(scope), dataset)

    def browser_page(self, area, task_id, ref, options):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, sql.BROWSER_PAGE,
                          area, task_id, ref, canonical_json_text(options))

    def alphas(self, policy, task_id, options):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, sql.ALPHA_BROWSER,
                          policy, task_id, canonical_json_text(options))

    def operation(self, operation_id):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, sql.OPERATION_RECEIPT, required_id(operation_id))

    def original(self, operation_id):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, sql.ORIGINAL_OPERATION, required_id(operation_id)) or None

    def check_registration(self, account_id, project_id, registration):
        """Open the reader snapshot only after the writer owns the admission lock."""
        spec = registration.spec
        operation = spec["operation_id"]
        with task_transaction(self._database, readonly=True) as session:
            if (session.account_id, session.project_id) != (account_id, project_id):
                raise TaskStorageError("TASK_BINDING_NOT_FOUND")
            if result(session, sql.ORIGINAL_OPERATION, operation):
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
            return result(session, sql.DISPOSITION_RECEIPT, required_id(task_id), required_id(operation_id))

    def action(self, task_id, action_id):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, sql.ACTION_RECEIPT, required_id(task_id), required_id(action_id))

    def queue_receipt(self, operation_id):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, sql.QUEUE_RECEIPT, required_id(operation_id))

    def recovery(self, snapshot):
        from .sql.simulations import RECOVERY_TARGETS
        with task_transaction(self._database, readonly=True) as session:
            return result(session, RECOVERY_TARGETS, canonical_json_text(current_revision(snapshot)))

    def assessments(self, policy, *, offset=0, limit=100):
        if not 0 <= offset <= 2**63 - 1 or not 1 <= limit <= 100:
            raise ValueError("Invalid assessment page")
        with task_transaction(self._database, readonly=True) as session:
            return result(session, sql.VISIBLE_ASSESSMENTS,
                          policy, offset, limit)

    def inspect(self, task_id):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, sql.TASK_SNAPSHOT, required_id(task_id))

    def observe(self, task_id, launch_id):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, sql.OBSERVE_LAUNCH,
                          required_id(task_id), required_id(launch_id))

    def model_totals(self, task_id):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, sql.TASK_MODEL_TOTALS, required_id(task_id))

    def capacity(self):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, sql.RUNTIME_STATUS)

    def waiting(self):
        with task_transaction(self._database, readonly=True) as session:
            return session.queries.all(
                sql.WAITING_TASKS, (session.account_id, session.project_id)
            )

    def batches(self, task_id, *, offset=0, limit=50):
        if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 500:
            raise ValueError("Invalid task batch page")
        with task_transaction(self._database, readonly=True) as session:
            return result(session, sql.TASK_BATCHES,
                          required_id(task_id), offset, limit)


def _matching_research(session, registration):
    """Newest visible root only. Compare the frozen request and roles, never a mutable label."""
    request = comparable_research_request(registration.request)
    roles = registration.spec["admission"]["input"]["roles"]
    options = dict(kind=request.get("mode", request["workflow"]), owner="all",
                   sort="created_at", direction="desc", page=1, page_size=100)
    while True:
        page = result(session, sql.BROWSER_PAGE, "tasks", None, None, canonical_json_text(options))
        if page["page"] != options["page"] or not page["items"] and page["total"]:
            raise TaskStorageError("EVIDENCE_UNAVAILABLE")
        for row in page["items"]:
            if row["task_kind"] != "research" or row["slots"] != registration.spec["slots"]:
                continue
            if comparable_research_request(row["request"]) != request:
                continue
            prior = result(session, sql.ORIGINAL_OPERATION, row["operation_id"])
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

    @property
    def can_control_queue(self):
        return self._control is not None

    @contextmanager
    def runtime(self, runtime_id):
        with self._database.owner() as holder:
            with task_transaction(holder) as session:
                epoch = result(session, sql.BIND_RUNTIME, required_id(runtime_id))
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
            return result(session, sql.CONFIRM_LAUNCH, snapshot["task_id"], snapshot["launch_id"],
                          runtime_id, runtime_epoch, lease)

    def approve_submission(self, grant, attempt, runtime_id):
        from .simulations import submission_reference
        from .sql.simulations import MARK_GROUP
        with task_transaction(self._held()) as session:
            return result(session, MARK_GROUP, worker_identity(grant, runtime_id=runtime_id),
                          submission_reference(attempt))

    def load(self, task_id):
        """Read the preparation-only control view. No launch or simulated permission."""
        task = self.consent_snapshot(task_id)
        if not task:
            raise TaskStorageError("TASK_NOT_ELIGIBLE")
        return dict(task, status="CREATED", budget={"limit": task["max_simulations"], "used": 0, "reserved": 0})

    def consent_snapshot(self, task_id):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, sql.CONSENT_SNAPSHOT, task_id)

    def inputs(self, grant):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, sql.WORKER_INPUT, worker_identity(grant))

    def control_queue(self, command, operation_id, expected=None):
        if self._control is None:
            raise TaskStorageError("DATABASE_ACCESS_DENIED")
        if command != "pause" and (type(expected) is not int or expected < 0):
            raise TaskStorageError("PRECONDITION_REQUIRED")
        with task_transaction(self._control()) as session:
            return result(session, sql.QUEUE_CONTROL, operation_id, command, expected)

    def rename(self, snapshot, name):
        return self._transition(snapshot, sql.RENAME_TASK, name)

    def register(self, admission):
        with task_transaction(self._database) as session:
            if "admission" in admission.spec:
                if self._check_registration is None:
                    raise TaskStorageError("DATABASE_ACCESS_DENIED")
                identity = (session.account_id, session.project_id)
                session.queries.run(sql.LOCK_RESEARCH_ADMISSION, identity)
                self._check_registration(*identity, admission)
            return result(session, sql.ADMIT_RESEARCH,
                          canonical_json_text(admission.spec), canonical_json_bytes(admission.request),
                          canonical_json_bytes(admission.configuration), canonical_json_bytes(admission.policy))

    def _transition(self, snapshot, statement, *values):
        expected = canonical_json_text(current_revision(snapshot))
        pinned = statement in (sql.CLAIM_LAUNCH, sql.PREPARE_LAUNCH, sql.CLOSE_LAUNCH, sql.ADVANCE_SESSION)
        with task_transaction(self._held() if pinned else self._database) as session:
            return result(session, statement, expected, *values)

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
            return result(session, sql.REQUEUE_TASK, canonical_json_text(expected), required_id(command), target)

    def claim(self, snapshot, *, runtime_id, runtime_epoch, lease):
        if not isinstance(lease, UUID) or type(runtime_epoch) is not int or runtime_epoch < 1:
            raise ValueError("Invalid Runtime lease")
        return self._transition(snapshot, sql.CLAIM_LAUNCH,
                                required_id(runtime_id), runtime_epoch, lease)

    def prepare(self, snapshot, lease, *, process_id):
        if type(process_id) is not int or process_id < 1:
            raise ValueError("Missing process ID")
        return self._transition(snapshot, sql.PREPARE_LAUNCH,
                                lease, process_id)

    def _session(self, snapshot, lease, state, outcome=None):
        return self._transition(snapshot, sql.ADVANCE_SESSION,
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
        return self._transition(snapshot, sql.STOP_TASK, required_id(reason))

    def mark_unknown(self, snapshot, lease, *, reason):
        return self._transition(snapshot, sql.MARK_LAUNCH_UNKNOWN,
                                lease, required_id(reason))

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
        return self._transition(snapshot, sql.CLOSE_LAUNCH,
                                lease, canonical_json_bytes(receipt))
