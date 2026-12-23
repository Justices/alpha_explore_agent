"""Typed access to the supervisor and query functions. No arbitrary SQL from callers."""

from contextlib import contextmanager
from dataclasses import asdict
from uuid import UUID

from alpha_research.domain.catalog_storage import CatalogStorageError
from alpha_research.domain.research_contract import require_current_research_contract
from alpha_research.domain.task_execution import DATABASE_REPORTS, TaskStorageError, current_revision, required_id
from alpha_research.state.fingerprint import canonical_json_bytes, canonical_json_text


@contextmanager
def task_transaction(database, *, readonly=False):
    try:
        with database.transaction(readonly=readonly) as session:
            yield session
    except CatalogStorageError as error:
        codes = {"CATALOG_CHANGED": "TASK_CHANGED", "CATALOG_REJECTED": "TASK_REJECTED",
                 "CATALOG_BINDING_NOT_FOUND": "TASK_BINDING_NOT_FOUND"}
        raise TaskStorageError(codes.get(error.code, error.code), error.sqlstate) from None


def worker_identity(grant, *, runtime_id=None):
    require_current_research_contract({"research_contract_version": grant.contract_version})
    fields = {**asdict(grant), "lease": str(grant.lease)}
    if runtime_id is not None:
        fields["runtime_id"] = runtime_id
    return canonical_json_text(fields)


def result(session, statement, *values):
    row = session.connection.execute(statement, (session.account_id, session.project_id, *values)).fetchone()
    if row is None or row["result"] is None:
        raise TaskStorageError("TASK_NOT_FOUND")
    return row["result"]


class TaskQueries:
    def __init__(self, database):
        self._database = database

    def report(self, area, *, task_id=None, offset=0, limit=50):
        if (area not in DATABASE_REPORTS or type(limit) is not int or not 1 <= limit <= 100
                or type(offset) is not int or not 0 <= offset <= 2**63 - 1):
            raise ValueError("Invalid report or page")
        with task_transaction(self._database, readonly=True) as session:
            return result(session, "SELECT ar.workbench_page(%s,%s,%s,%s,%s::bigint,%s::integer) AS result",
                          area, task_id, offset, limit)

    def diagnostics(self, scope, dataset):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, "SELECT ar.diagnostic_facts(%s,%s,%s::jsonb,%s) AS result",
                          canonical_json_text(scope), dataset)

    def browser_page(self, area, task_id, ref, options):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, "SELECT ar.browser_page(%s,%s,%s,%s,%s,%s::jsonb) AS result",
                          area, task_id, ref, canonical_json_text(options))

    def alphas(self, policy, task_id, options):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, "SELECT ar.alpha_browser(%s,%s,%s,%s,%s::jsonb) AS result",
                          policy, task_id, canonical_json_text(options))

    def operation(self, operation_id):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, "SELECT ar.operation_receipt(%s,%s,%s) AS result", required_id(operation_id))

    def assessments(self, policy, *, offset=0, limit=100):
        if not 0 <= offset <= 2**63 - 1 or not 1 <= limit <= 100:
            raise ValueError("Invalid assessment page")
        with task_transaction(self._database, readonly=True) as session:
            return result(session, "SELECT ar.visible_assessments(%s,%s,%s,%s::bigint,%s::integer) AS result",
                          policy, offset, limit)

    def inspect(self, task_id):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, "SELECT ar.task_snapshot(%s,%s,%s) AS result", required_id(task_id))

    def observe(self, task_id, launch_id):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, "SELECT ar.observe_launch(%s,%s,%s,%s) AS result",
                          required_id(task_id), required_id(launch_id))

    def model_totals(self, task_id):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, "SELECT ar.task_model_totals(%s,%s,%s) AS result", required_id(task_id))

    def capacity(self):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, "SELECT ar.runtime_status(%s,%s) AS result")

    def waiting(self):
        with task_transaction(self._database, readonly=True) as session:
            return session.connection.execute(
                "SELECT * FROM ar.waiting_tasks(%s,%s)", (session.account_id, session.project_id)
            ).fetchall()

    def batches(self, task_id, *, offset=0, limit=50):
        if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 500:
            raise ValueError("Invalid task batch page")
        with task_transaction(self._database, readonly=True) as session:
            return result(session, "SELECT ar.task_batches(%s,%s,%s,%s::bigint,%s::integer) AS result",
                          required_id(task_id), offset, limit)


class TaskSupervisorStore:
    """Each mutation returns a fresh snapshot only after commit. A lease is never included in it."""

    def __init__(self, database):
        self._database = database

    @contextmanager
    def runtime(self, runtime_id):
        with self._database.owner():
            with task_transaction(self._database) as session:
                epoch = result(session, "SELECT ar.bind_runtime(%s,%s,%s) AS result", required_id(runtime_id))
            yield epoch

    def load(self, task_id):
        """Read the preparation-only control view. No launch or simulated permission."""
        task = self.consent_snapshot(task_id)
        if not task:
            raise TaskStorageError("TASK_NOT_ELIGIBLE")
        return dict(task, status="CREATED", budget={"limit": task["max_simulations"], "used": 0, "reserved": 0})

    def consent_snapshot(self, task_id):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, "SELECT coalesce(ar.consent_snapshot(%s,%s,%s),'{}') AS result", task_id)

    def inputs(self, grant):
        with task_transaction(self._database, readonly=True) as session:
            return result(session, "SELECT ar.worker_input(%s,%s,%s::jsonb) AS result", worker_identity(grant))

    def pause(self, paused):
        with task_transaction(self._database) as session:
            return result(session, "SELECT ar.pause_runtime(%s,%s,%s) AS result", paused)

    def rename(self, snapshot, name):
        return self._transition(snapshot, "SELECT ar.rename_task(%s,%s,%s::jsonb,%s) AS result", name)

    def register(self, admission):
        with task_transaction(self._database) as session:
            return result(session, "SELECT ar.admit_research(%s,%s,%s::jsonb,%s,%s,%s) AS result",
                          canonical_json_text(admission.spec), canonical_json_bytes(admission.request),
                          canonical_json_bytes(admission.configuration), canonical_json_bytes(admission.policy))

    def _transition(self, snapshot, sql, *values):
        expected = canonical_json_text(current_revision(snapshot))
        with task_transaction(self._database) as session:
            return result(session, sql, expected, *values)

    def requeue(self, snapshot, *, command, target=None):
        return self._transition(snapshot, "SELECT ar.requeue_task(%s,%s,%s::jsonb,%s,%s) AS result",
                                required_id(command), target)

    def claim(self, snapshot, *, runtime_id, runtime_epoch, lease):
        if not isinstance(lease, UUID) or type(runtime_epoch) is not int or runtime_epoch < 1:
            raise ValueError("Invalid Runtime lease")
        return self._transition(snapshot, "SELECT ar.claim_launch(%s,%s,%s::jsonb,%s,%s::bigint,%s) AS result",
                                required_id(runtime_id), runtime_epoch, lease)

    def prepare(self, snapshot, lease, *, process_id):
        if type(process_id) is not int or process_id < 1:
            raise ValueError("Missing process ID")
        return self._transition(snapshot, "SELECT ar.prepare_launch(%s,%s,%s::jsonb,%s,%s::integer) AS result",
                                lease, process_id)

    def _session(self, snapshot, lease, state, outcome=None):
        return self._transition(snapshot, "SELECT ar.advance_session(%s,%s,%s::jsonb,%s,%s,%s::bytea) AS result",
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
        return self._transition(snapshot, "SELECT ar.stop_task(%s,%s,%s::jsonb,%s) AS result", required_id(reason))

    def mark_unknown(self, snapshot, lease, *, reason):
        return self._transition(snapshot, "SELECT ar.mark_launch_unknown(%s,%s,%s::jsonb,%s,%s) AS result",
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
        return self._transition(snapshot, "SELECT ar.close_launch(%s,%s,%s::jsonb,%s,%s) AS result",
                                lease, canonical_json_bytes(receipt))
