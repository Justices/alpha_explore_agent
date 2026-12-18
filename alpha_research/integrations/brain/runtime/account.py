"""Own the account HTTP session, workers, capacity and admitted task bindings."""

from alpha_research.domain.simulation_limits import MAX_SLOTS
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from hashlib import sha256
from threading import Event, Lock, RLock
from uuid import uuid4

from alpha_research.integrations.brain.common import PlatformError
from alpha_research.state.capacity import SlotAllocator
from alpha_research.integrations.brain.runtime.audit import AlphaAuditReader
from alpha_research.integrations.brain.runtime.bindings import (
    TaskCapacityBinding,
    RuntimeStopToken,
)
from alpha_research.integrations.brain.runtime.capacity import TaskSimulationCapacity
from alpha_research.integrations.brain.runtime.capacity_timing import retained_occupancy_timing
from alpha_research.integrations.brain.runtime.slot_activity import TaskSlotDisplay
from alpha_research.integrations.brain.runtime.catalog import CatalogReader
from alpha_research.integrations.brain.runtime.catalog_snapshots import CatalogSnapshotRepository
from alpha_research.integrations.brain.runtime.catalog_maintenance import CatalogMaintenanceService
from alpha_research.integrations.brain.runtime.admission import SimulationAdmission
from alpha_research.integrations.brain.runtime.collector import SimulationCollector
from alpha_research.integrations.brain.runtime.history import SimulationHistory
from alpha_research.integrations.brain.runtime.identity import AccountIdentity
from alpha_research.integrations.brain.runtime.jobs import SimulationJobs
from alpha_research.integrations.brain.runtime.ledger import SubmissionLedger
from alpha_research.integrations.brain.runtime.submission import (
    SimulationSubmissionService,
)
from alpha_research.integrations.brain.runtime.tags import ResearchTagService
from alpha_research.integrations.brain.runtime.task import (
    BrainTaskRuntime,
    CaseServices,
)
from alpha_research.integrations.brain.runtime.transport import BrainTransport
from alpha_research.integrations.brain.runtime.workspace import CaseWorkspace
from alpha_research.state.operation_lock import SubmissionGate
from alpha_research.state.paths import CATALOG_SNAPSHOT_ROOT


class BrainAccountRuntime:
    def __init__(self, state_root, *, client, snapshot_root=None, poll_timeout=1200):
        self.state_root = Path(state_root).resolve()
        self.snapshot_root = Path(snapshot_root or CATALOG_SNAPSHOT_ROOT).resolve()
        self.runtime_id = uuid4().hex
        self.client = client
        self.transport = BrainTransport(client)
        self.identity = AccountIdentity(client, self.state_root)
        self.ledger = SubmissionLedger(self.state_root)
        self._slot_display = TaskSlotDisplay()
        self.history = SimulationHistory(
            transport=self.transport,
            identity=self.identity,
            ledger=self.ledger,
            shared_state=self.state_root,
        )
        self.snapshots = CatalogSnapshotRepository(self.snapshot_root, self.identity)
        self.catalog = CatalogReader(
            transport=self.transport,
            snapshots=self.snapshots,
            workspace=CaseWorkspace(self.state_root, self.snapshot_root, None),
        )
        self.allocator = SlotAllocator(8)
        self.closing = Event()
        self.catalog_maintenance = CatalogMaintenanceService(
            transport=self.transport, snapshots=self.snapshots,
            closing=self.closing)
        self.executor = ThreadPoolExecutor(
            max_workers=MAX_SLOTS, thread_name_prefix="brain-account"
        )
        self.poll_timeout = poll_timeout
        self._lock = RLock()
        self._close_lock = Lock()
        self._sessions = {}
        # Latest closed connection snapshots are bounded and diagnostic only.
        # A runtime restart or eviction leaves them explicitly unavailable.
        self._closed_observations = {}
        self._task_connections = set()
        self._retired_tasks = set()
        self._closed = False

    @property
    def catalog_account(self):
        return self.client.catalog_account

    def local_profile_catalog(self):
        """Expose only local, account-bound catalog evidence for profile plans."""
        from alpha_research.integrations.brain.profile_catalog import LocalProfileCatalog
        return LocalProfileCatalog.for_account(self.snapshot_root, self.catalog_account, self.client.base_url)

    def replace_credentials(self, credentials):
        return self.client.replace_credentials(credentials)

    def allocation_snapshot(self):
        return self.allocator.snapshot()

    def has_task_allocation(self, task_id):
        return task_id in self.allocation_snapshot()["allocations"]

    def is_closing(self):
        return self.closing.is_set()

    def submit_background(self, function, *args, **kwargs):
        return self.executor.submit(function, *args, **kwargs)

    def open_task(self, binding, *, stop_signals):
        if not isinstance(binding, TaskCapacityBinding):
            raise TypeError("task runtime requires a TaskCapacityBinding")
        if (
            binding.runtime_id != self.runtime_id
            or binding.shared_state != self.state_root
        ):
            raise PlatformError("task binding belongs to a different account runtime")
        with self._lock:
            if self.closing.is_set():
                raise PlatformError("account runtime is closing")
            if binding.slots:
                if (
                    binding.task_id in self._task_connections
                    or binding.task_id in self._retired_tasks
                    or self.allocator.snapshot()["allocations"].get(binding.task_id)
                    != binding.slots
                ):
                    raise PlatformError(
                        "task has no exclusive full capacity reservation"
                    )
                self._task_connections.add(binding.task_id)
            session_id = uuid4().hex
            jobs = SimulationJobs(self.executor, binding.slots)
            capacity = TaskSimulationCapacity(
                binding=binding, ledger=self.ledger, identity=self.identity
            )
            tags = ResearchTagService(
                transport=self.transport,
                identity=self.identity,
                state_root=binding.state_root,
            )

            # Each admitted task retains one operator version across its cases.
            # Hash the task ID rather than using caller text as a path component.
            operator_root = (
                binding.state_root / "platform" / "task_catalogs"
                / sha256(binding.task_id.encode("utf-8")).hexdigest()
                if binding.task_id else None
            )

            def case_factory(case):
                workspace = CaseWorkspace(binding.state_root, self.snapshot_root, case)
                catalog = CatalogReader(
                    transport=self.transport,
                    workspace=workspace,
                    snapshots=self.snapshots,
                    operator_root=operator_root,
                )
                collector = SimulationCollector(
                    transport=self.transport,
                    workspace=workspace,
                    history=self.history,
                    tags=tags,
                    poll_timeout=self.poll_timeout,
                )
                submission = SimulationSubmissionService(
                    transport=self.transport,
                    workspace=workspace,
                    identity=self.identity,
                    admission=SimulationAdmission(catalog=catalog, workspace=workspace,
                        snapshots=self.snapshots, origin=self.transport.client.base_url),
                    history=self.history,
                    collector=collector,
                    jobs=jobs,
                    tags=tags,
                    capacity=capacity,
                    shared_state=self.state_root,
                    stop_signals=RuntimeStopToken(stop_signals, self.closing),
                    poll_timeout=self.poll_timeout,
                    task_id=(
                        binding.task_id
                        if binding.task_id
                        and (
                            self.state_root
                            / "research_tasks"
                            / binding.task_id
                            / "task.json"
                        ).is_file()
                        else None
                    ),
                )
                return CaseServices(
                    workspace,
                    catalog,
                    AlphaAuditReader(transport=self.transport, workspace=workspace),
                    submission,
                )

            task = BrainTaskRuntime(
                binding=binding,
                transport=self.transport,
                history=self.history,
                tags=tags,
                jobs=jobs,
                capacity=capacity,
                case_factory=case_factory,
                on_close=lambda: self._release_connection(session_id, binding),
                closing=self.closing,
            )
            self._sessions[session_id] = task
            return task

    def _release_connection(self, session_id, binding):
        with self._lock:
            session = self._sessions.pop(session_id, None)
            if binding.slots and session is not None and session.observations is not None:
                key = (binding.task_id, binding.launch_id)
                self._closed_observations.pop(key, None)
                self._closed_observations[key] = session.observations.snapshot()
                while len(self._closed_observations) > 64:
                    self._closed_observations.pop(next(iter(self._closed_observations)))
            if binding.slots:
                self._task_connections.discard(binding.task_id)
                if binding.task_id in self._retired_tasks:
                    self._retired_tasks.discard(binding.task_id)
                    self.allocator.release(binding.task_id)

    def runtime_observations(self, task_id, launch_id):
        """One exact admitted connection; not a persisted task-lifetime total."""
        with self._lock:
            for task in self._sessions.values():
                if (task.binding.task_id == task_id and task.binding.launch_id == launch_id
                        and task.observations is not None):
                    return {"scope": "admitted_connection", "state": "active",
                            "rows": task.observations.snapshot()}
            rows = self._closed_observations.get((task_id, launch_id))
            if rows is not None:
                return {"scope": "admitted_connection", "state": "closed",
                        "rows": [dict(row) for row in rows]}
        return None

    def retire_task(self, task_id):
        with self._lock:
            if task_id in self._task_connections:
                self._retired_tasks.add(task_id)
            else:
                self.allocator.release(task_id)

    @contextmanager
    def task_maintenance(self, task_id):
        """Exclude new connections while an idle task's local files are removed."""
        with self._lock:
            if (task_id in self._task_connections
                    or any(session.binding.task_id == task_id for session in self._sessions.values())
                    or task_id in self.allocator.snapshot()["allocations"]):
                raise ValueError("研究的回测连接或槽位仍在运行，请等待退出后删除")
            yield

    def task_occupancy_timing(self, task_id):
        """On-demand detail projection; avoid a full scan per task-list refresh."""
        try:
            # Read only an already established account namespace. Do not create
            # identity evidence just to render a historical status report.
            key_path = self.state_root / "platform" / ".catalog-snapshot-key"
            if not key_path.is_file():
                return None
            return retained_occupancy_timing(self.ledger, self.identity.namespace(), task_id)
        except (OSError, ValueError, TypeError, PlatformError):
            return None

    def capacity_snapshot(self):
        return self._capacity_snapshot()

    def task_capacity_snapshot(self, task_id):
        """Include only the selected task's request counts in its detail view."""
        return self._capacity_snapshot(detail_task=task_id)

    def _capacity_snapshot(self, *, detail_task=None):
        by_task, own = {}, []
        account = self.identity.namespace()
        markers = list(self.ledger.pending(account))
        for path, marker in markers:
            task_id = self.ledger.owner(path, marker)
            if task_id is not None:
                by_task[task_id] = by_task.get(task_id, 0) + 1
                if detail_task == task_id:
                    own.append((path, marker))
        result = {
            "limit": MAX_SLOTS,
            "pending": len(markers),
            "available": max(0, MAX_SLOTS - len(markers)),
            "by_task": by_task,
        }
        if detail_task is not None:
            result["occupied_slots"] = self._slot_display.rows(detail_task, account, own, by_task)
        return result

    def begin_shutdown(self):
        with SubmissionGate(self.state_root):
            self.closing.set()
        self.allocator.close()

    def close(self):
        with self._close_lock:
            self._close()

    def _close(self):
        with self._lock:
            if self._closed:
                return
            self._closed = True
        failures = []
        try:
            self.begin_shutdown()
        except BaseException as exc:
            failures.append(exc)
            self.closing.set()
            self.allocator.close()
        with self._lock:
            sessions = tuple(self._sessions.values())
        for session in sessions:
            try:
                session.close()
            except BaseException as exc:
                failures.append(exc)
        try:
            self.executor.shutdown(wait=True)
        except BaseException as exc:
            failures.append(exc)
        try:
            self.transport.drain()
        except BaseException as exc:
            failures.append(exc)
        try:
            self.client.close()
        except BaseException as exc:
            failures.append(exc)
        if failures:
            first = failures[0]
            for failure in failures[1:]:
                first.add_note(
                    "Additional runtime cleanup failure: " + type(failure).__name__
                )
            raise first
