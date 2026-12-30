"""C, D, F, N1, X1, X2, Y3. Use the real account lock and restricted roles."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, nullcontext
from threading import Barrier, Event, Thread
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from alpha_research.application.cli import run_application
from alpha_research.application.database_supervisor import DatabaseSupervisor
from alpha_research.application.launch_handoff import Handoff
from alpha_research.application.research_arguments import parse_research_arguments
from alpha_research.application.task_composition import database_application
from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.state.fingerprint import canonical_json_bytes
from alpha_research.state.postgresql.tasks import TaskSupervisorStore
from tests.database_case import DatabaseCase
from workbench.api.requests import launch_request


class ActionContracts(DatabaseCase):
    def test_duplicate_scope_uses_frozen_roles_and_all_visible_tasks_in_one_project(self):
        from alpha_research.application.task_composition import open_database_supervisor
        from alpha_research.application.database_tasks import register_research
        from alpha_research.domain.task_execution import current_revision
        from tests.database_case import options
        from workbench.application.database import DatabaseWorkbench

        def register(writer, *, lead="one", confirm=None):
            incoming = dict(category="run-campaign", version=2,
                            input=dict(roles={"lead": lead, "executor": "two"}))
            if confirm:
                incoming["confirm_duplicate_of"] = confirm
            return register_research(writer, self.request, **options(), admission=incoming)

        first = register(self.writer)
        second = register(self.writer, lead="other")
        self.assertNotEqual(first["task_id"], second["task_id"])
        # Force a second page of this same workflow without exercising external services.
        for _ in range(100):
            self.register(slots=3)
        with self.assertRaisesRegex(TaskStorageError, "DUPLICATE_RESEARCH") as blocked:
            register(self.writer)
        self.assertEqual(blocked.exception.existing_task_id, first["task_id"])
        project = uuid4()
        self.admin.execute("INSERT INTO ar.project(project_id,project_key) VALUES(%s,%s)", (project, project.hex))
        with open_database_supervisor(environment=dict(self.env, ALPHA_RESEARCH_DB_PROJECT=project.hex)) as writer:
            self.assertTrue(register(writer)["new_admission"])
        env = dict(self.env, ALPHA_RESEARCH_DB_CLEANUP_DSN=self.dsn + " user=task_cleanup")
        with closing(DatabaseWorkbench(env)) as db:
            deletion = {k: v for k, v in current_revision(first).items() if k != "session_revision"}
            db.remove({**deletion, "confirm": True})
        with self.assertRaisesRegex(TaskStorageError, "DUPLICATE_TARGET_CHANGED"):
            register(self.writer, confirm=first["task_id"])
        self.assertTrue(register(self.writer)["new_admission"])

    def test_concurrent_http_launch_and_repeat_are_serialized_across_workbenches(self):
        from http.server import BaseHTTPRequestHandler
        import os
        import requests
        from workbench.application.workspace import WorkbenchWorkspace
        from workbench.http.handler import handler_for
        from workbench.serve import WorkbenchServer

        runtime, _ = self.production_fixture()
        self.addCleanup(runtime.close)
        self.writer.control_queue("pause", uuid4().hex)
        self.enterContext(patch.dict(os.environ, self.env))
        self.enterContext(patch.object(WorkbenchWorkspace, "configured_credentials_available", return_value=True))
        self.enterContext(patch("alpha_research.agents.readiness.check_registered_roles",
                                return_value={"status": "READY_LOCAL"}))
        clients = []
        for _ in range(2):
            server = self.enterContext(WorkbenchServer(("127.0.0.1", 0), BaseHTTPRequestHandler))
            port = server.server_port
            server.RequestHandlerClass = handler_for([], port, credentials_from_config=True,
                                                     runtime_transport=SimpleNamespace(account=runtime))
            self.addCleanup(server.RequestHandlerClass.workspace_resources.close)
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            self.addCleanup(thread.join, 5)
            self.addCleanup(server.shutdown)
            origin = f"http://127.0.0.1:{port}"
            state = requests.get(origin + "/api/credentials", timeout=10).json()
            self.assertIs(state["research_duplicate_guard"], True)
            clients.append((origin + "/api/launch", {"Origin": origin, "X-Expected-Workspace": state["workspace_revision"]}))

        def post(index, body):
            url, headers = clients[index]
            response = requests.post(url, headers=headers, json=body, timeout=20)
            return response.status_code, response.json()

        def race(bodies):
            ready = Barrier(2)
            def send(index):
                ready.wait(timeout=5)
                return post(index, bodies[index])
            with ThreadPoolExecutor(2) as pool:
                return sorted(pool.map(send, range(2)), key=lambda pair: pair[0])

        base = dict(region="USA", objective="synthetic", universe="TOP", simulation_slots=2,
                    max_batches=1, lead="codex", executor="codex", dataset_ids=["one", "two"])
        for previous in (None, "repeat"):
            bodies = [dict(base, operation_id=uuid4().hex, task_name="A"),
                      dict(base, operation_id=uuid4().hex, task_name="B", dataset_ids=["two", "one"],
                           ppa=False, delay=1, continuous=False)]
            if previous:
                for body in bodies:
                    body["confirm_duplicate_of"] = first
            (ok, accepted), (conflict, rejected) = race(bodies)
            self.assertEqual((ok, conflict), (202, 409), (accepted, rejected))
            self.assertTrue(accepted["accepted"])
            self.assertEqual(rejected["code"], "DUPLICATE_RESEARCH")
            self.assertIs(rejected["accepted"], False)
            self.assertEqual(rejected["existing_task_id"], accepted["task_id"])
            self.assertEqual({accepted["operation_id"], rejected["operation_id"]},
                             {body["operation_id"] for body in bodies})
            self.assertFalse(self.reader.operation(rejected["operation_id"])["accepted"])
            self.assertEqual(len(self.reader.report("tasks")["rows"]), 2 if previous else 1)
            if not previous:
                first = accepted["task_id"]
                self.assertEqual(post(1, dict(base, confirm_duplicate_of=True))[0], 400)
                self.assertEqual(post(1, dict(base, confirm_duplicate_of=first, max_batches=3))[1]["code"],
                                 "DUPLICATE_TARGET_CHANGED")
        self.assertNotEqual(first, accepted["task_id"])
        confirmed = next(body for body in bodies if body["operation_id"] == accepted["operation_id"])
        status, replay = post(0, confirmed)
        self.assertEqual((status, replay["replayed"], replay["task_id"]), (200, True, accepted["task_id"]))
        self.assertEqual(self.reader.original(confirmed["operation_id"])["admission"]["confirm_duplicate_of"], first)
        self.assertEqual(post(0, dict(confirmed, confirm_duplicate_of=accepted["task_id"]))[1]["code"],
                         "OPERATION_CONFLICT")
        self.assertEqual(post(1, dict(base, operation_id=uuid4().hex, max_batches=3))[0], 202)
        self.assertEqual(len(self.reader.report("tasks")["rows"]), 3)
        self.assertEqual(self.posts, [])

    def test_queue_actions_replay_only_the_original_pause(self):
        first = self.writer.control_queue("pause", uuid4().hex)
        op = uuid4().hex
        resumed = self.writer.control_queue("resume-queue", op, first["queue_revision"])
        second = self.writer.control_queue("pause", uuid4().hex)
        self.assertGreater(second["queue_revision"], resumed["queue_revision"])
        replay = self.writer.control_queue("resume-queue", op, first["queue_revision"])
        self.assertEqual(replay["queue_revision"], resumed["queue_revision"])
        self.assertTrue(replay["replayed"])
        self.assertTrue(replay["current"]["queue_paused"])
        self.assertEqual(self.reader.queue_receipt(op)["current"]["queue_revision"], second["queue_revision"])
        with self.assertRaisesRegex(TaskStorageError, "OPERATION_CONFLICT"):
            self.writer.control_queue("resume", uuid4().hex, first["queue_revision"])
        with self.assertRaisesRegex(TaskStorageError, "PRECONDITION_REQUIRED"):
            self.writer.control_queue("resume", uuid4().hex)
        with self.assertRaisesRegex(TaskStorageError, "OPERATION_CONFLICT"):
            self.register(operation_id=op)
        with closing(DatabaseSupervisor(self.reader, self.writer, "blocked", self.fail)) as supervisor:
            self.register()
            supervisor.dispatch()
            self.assertEqual(self.occupied(), 0)
        self.assertTrue(self.reader.capacity()["stop_requested"])

    def test_replayed_action_after_another_generation_preserves_receipt(self):
        running, _ = self.start()
        previous = self.finish(running, "unresolved")
        self.assertIsNone(previous["stop_requested_at"])
        with self.assertRaisesRegex(TaskStorageError, "PRECONDITION_REQUIRED"):
            self.writer.requeue(previous, command="resume")
        self.assertEqual(self.reader.inspect(previous["task_id"])["generation"], previous["generation"])
        action = uuid4().hex
        a = self.writer.requeue(previous, command="resume", action_id=action)
        self.lease = uuid4()
        running, _ = self.start(a)
        b = self.writer.requeue(self.finish(running, "unresolved"), command="resume", action_id=uuid4().hex)
        replay = self.writer.requeue(previous, command="resume", action_id=action)
        self.assertTrue(replay["replayed"])
        self.assertEqual(replay["accepted_launch_id"], a["launch_id"])
        self.assertEqual(replay["current"]["launch_id"], b["launch_id"])
        self.assertEqual(self.reader.action(a["task_id"], action)["generation"], 2)
        self.assertEqual(self.reader.observe(a["task_id"], a["launch_id"])["wait_status"], "superseded")
        with self.assertRaisesRegex(TaskStorageError, "OPERATION_CONFLICT"):
            self.writer.requeue(previous, command="continue", action_id=action)
        with self.assertRaisesRegex(TaskStorageError, "TASK_CHANGED"):
            self.writer.requeue(previous, command="resume", action_id=uuid4().hex)
        self.assertEqual(self.occupied(), 0)

    def test_missing_delivery_role_refuses_new_generation_but_preserves_action_receipt(self):
        active, _ = self.start()
        closed = self.finish(active, "unresolved")
        supervisor = DatabaseSupervisor(self.reader, self.writer, "local", Mock(),
                                        available=lambda role: role != "RUNTIME")
        original = dict(task_id=closed["task_id"], launch_id=closed["launch_id"], revision=closed["revision"],
                        command="resume", action_id=uuid4().hex)
        with self.assertRaisesRegex(TaskStorageError, "DATABASE_ACCESS_DENIED"):
            supervisor.resume(**original)
        self.assertEqual(self.reader.inspect(closed["task_id"])["launch_id"], closed["launch_id"])
        accepted = self.writer.requeue(closed, command="resume", action_id=original["action_id"])
        self.assertEqual(supervisor.resume(**original)["accepted_launch_id"], accepted["launch_id"])
        self.assertEqual(self.occupied(), 0)

    def test_cross_entry_omission_replays_without_configuration_or_dispatch(self):
        runtime, _ = self.production_fixture()
        self.writer.control_queue("pause", uuid4().hex)
        options = dict(region="USA", objective="synthetic", universe="TOP", max_batches=1)
        roles = dict(lead="codex", executor="codex")
        op = uuid4().hex
        _, request = launch_request(options, planning=False)
        args = parse_research_arguments(["run-campaign", "--region", "USA", "--universe", "TOP",
                                         "--objective", "synthetic", "--max-batches", "1"])
        with database_application(environment=self.env, runtime=runtime) as app, patch(
                "alpha_research.agents.readiness.check_registered_roles", return_value={"status": "READY_LOCAL"}):
            row = app.start(request, roles, operation_id=op, slots=8, entry="http")
            self.assertEqual(row["slots"], 8)
            app.supervisor.rename(row["task_id"], "改名")
            with patch.object(app.configuration, "snapshot", side_effect=AssertionError), patch.object(
                    app.supervisor, "dispatch", side_effect=AssertionError):
                receipt = app.start(args, roles, operation_id=op)
                self.assertEqual(receipt["initial_launch_id"], row["launch_id"])
                self.assertEqual(row["request_kind"], "run-campaign")
                for field in ("operation_id", "request_kind", "initial_launch_id", "accepted_at", "request_sha256"):
                    self.assertEqual(receipt[field], row[field])
                self.assertEqual(row["current"]["task_id"], row["task_id"])
                self.assertEqual(receipt["current"]["task_name"], "改名")
                args.simulation_slots = 8
                with self.assertRaisesRegex(TaskStorageError, "OPERATION_CONFLICT"):
                    app.start(args, roles, operation_id=op)
                for value in (0, False, 9):
                    args.simulation_slots = value
                    with self.assertRaises(ValueError):
                        app.start(args, roles, operation_id=op)
            args.simulation_slots = 8
            with self.assertRaisesRegex(TaskStorageError, "DUPLICATE_RESEARCH") as duplicate:
                app.start(args, roles, operation_id=uuid4().hex)
            self.assertEqual(duplicate.exception.recovery_details()["existing_task_id"], row["task_id"])
            args.simulation_slots = 1
            self.assertNotEqual(app.start(args, roles)["task_id"], row["task_id"])

    def test_bad_external_snapshot_blocks_admission_and_is_not_empty(self):
        stamp = "2026-12-28T00:00:00Z"
        body = dict(summary=dict(checked_at=stamp), active_until=["unknown"])
        self.admin.execute(
            """SELECT ar.task_proof(%s,%s,'platform_account',%s,%s,'brain_occupancy_check',%s,
                   protocol=>'brain_occupancy_check_v2',metadata=>%s::jsonb)""",
            (self.account, self.project, str(self.account), stamp, canonical_json_bytes(body),
             canonical_json_bytes(body).decode()))
        state = self.reader.capacity()
        self.assertIsNone(state["occupied"])
        self.assertEqual(state["capacity_basis"], "INVALID")
        self.assertFalse(state["capacity_valid"])
        queued = self.register()
        with self.assertRaisesRegex(TaskStorageError, "CAPACITY_WAIT"):
            self.claim(queued)
        self.assertEqual(self.writer.stop(queued, reason="stop")["status"], "cancelled")

    def test_lost_claim_prepare_and_close_confirmations_are_not_reissued(self):
        queued = self.register()
        calls = []
        def disconnect_after_return(fn):
            def lost(*args, **kwargs):
                fn(*args, **kwargs)
                raise TaskStorageError("DATABASE_UNAVAILABLE")
            return lost
        def run(grant, inputs):
            calls.append(grant.launch_id)
            raise ValueError("synthetic worker exit")
        with closing(DatabaseSupervisor(self.reader, self.writer, "owner", run)) as supervisor, (
                patch.object(self.writer, "claim", side_effect=disconnect_after_return(self.writer.claim))
        ) as claim, patch.object(self.writer, "prepare", side_effect=disconnect_after_return(self.writer.prepare)) as prepare, (
                patch.object(self.writer, "close", side_effect=disconnect_after_return(self.writer.close))
        ) as end:
            supervisor.dispatch()
            observed = supervisor.wait(queued["task_id"], external_timeout=15)
            self.assertTrue(observed["closed_at"], observed)
            self.assertEqual([claim.call_count, prepare.call_count, end.call_count], [1, 1, 1])
            self.assertEqual(calls, [queued["launch_id"]])
            self.assertEqual(self.occupied(), 0)

    def test_close_timeout_retains_owner_and_reports_original_launch(self):
        started, done, released = Event(), Event(), Event()
        queued = self.register()

        def execute(grant, inputs):
            started.set()
            done.wait(15)
            raise TaskStorageError("TASK_STOPPED")

        supervisor = DatabaseSupervisor(self.reader, self.writer, "owner", execute)
        try:
            supervisor.dispatch()
            self.assertTrue(started.wait(10))
            self.assertFalse(supervisor.delivery_revoked())
            with self.assertRaisesRegex(TaskStorageError, "RUNTIME_UNCONFIRMED") as blocked:
                supervisor.close(timeout=0.01)
            self.assertTrue(supervisor.delivery_revoked())
            supervisor.after_drain(released.set)
            self.assertFalse(released.is_set())
            pending, = blocked.exception.pending
            self.assertEqual(pending["launch_id"], queued["launch_id"])
            self.assertEqual(self.occupied(), queued["slots"])
        finally:
            done.set()
            supervisor.close()
        self.assertTrue(released.wait(3))
        self.assertEqual(self.occupied(), 0)

    def test_omitted_iterations_distinct_from_explicit_one_across_entries(self):
        runtime, _ = self.production_fixture()
        self.writer.control_queue("pause", uuid4().hex)
        roles = dict(lead="codex", executor="codex")
        op = uuid4().hex
        _, original = launch_request(dict(workflow="super", region="USA", objective="signal"), planning=False)
        args = parse_research_arguments(["run-super", "--region", "USA", "--objective", "signal"])
        with database_application(environment=self.env, runtime=runtime) as app, patch(
                "alpha_research.agents.readiness.check_registered_roles", return_value={"status": "READY_LOCAL"}):
            saved = app.start(original, roles, entry="http", operation_id=op)
            prior = app.start(args, roles, operation_id=op)
            self.assertEqual(prior["launch_id"], saved["launch_id"])
            args.max_iterations = 1
            with self.assertRaisesRegex(TaskStorageError, "OPERATION_CONFLICT"):
                app.start(args, roles, operation_id=op)
            with self.assertRaisesRegex(TaskStorageError, "DUPLICATE_RESEARCH"):
                app.start(args, roles, operation_id=uuid4().hex)
            repeated = parse_research_arguments(["run-super", "--region", "USA", "--objective", "signal",
                                                 "--confirm-duplicate-of", saved["task_id"]])
            extra = app.start(repeated, roles, confirm_duplicate_of=repeated.confirm_duplicate_of)
            self.assertNotEqual(extra["task_id"], saved["task_id"])

    def test_idle_resident_rechecks_without_dispatch_from_wait(self):
        started, exit_allowed = Event(), Event()
        def run(grant, inputs):
            started.set()
            exit_allowed.wait(10)
            raise ValueError("test shutdown")
        with closing(DatabaseSupervisor(self.reader, self.writer, "owner", run)) as supervisor:
            supervisor.monitor()
            row = self.register()
            try:
                self.assertTrue(started.wait(12))
                writer = Mock()
                observer = DatabaseSupervisor(self.reader, writer, None, None)
                observed = observer.wait(row["task_id"], external_timeout=0)
                self.assertEqual(observed["wait_status"], "timed_out")
                self.assertEqual(observed["reserved_slots"], row["slots"])
                self.assertEqual(observed["launch_id"], row["launch_id"])
                writer.stop.assert_not_called()
                writer.close.assert_not_called()
                with ThreadPoolExecutor(max_workers=1) as pool:
                    local = pool.submit(supervisor.wait, row["task_id"], external_timeout=0)
                    try:
                        with self.assertRaises(TimeoutError):
                            local.result(timeout=0.15)
                    finally:
                        exit_allowed.set()
                    self.assertTrue(local.result(timeout=10)["closed_at"])
            finally:
                exit_allowed.set()
            self.assertTrue(supervisor.wait(row["task_id"], external_timeout=10)["closed_at"])

    def test_wait_reports_repeated_confirmation_failure_before_explicit_close(self):
        row = self.register()
        execute = Mock(side_effect=ValueError("worker failure"))
        supervisor = DatabaseSupervisor(self.reader, self.writer, "owner", execute, confirmation_timeout=0.05)
        attempted = Event()

        def deny(*args, **kwargs):
            attempted.set()
            raise TaskStorageError("DATABASE_ACCESS_DENIED")

        try:
            denied = TaskStorageError("DATABASE_ACCESS_DENIED")
            with (patch.object(self.writer, "close", side_effect=denied),
                  patch.object(self.writer, "confirm", side_effect=deny)):
                supervisor.dispatch()
                self.assertTrue(attempted.wait(5))
                with self.assertRaisesRegex(TaskStorageError, "RUNTIME_UNCONFIRMED") as caught:
                    supervisor.wait(row["task_id"])
                pending, = caught.exception.pending
                self.assertEqual(pending["stage"], "close")
                self.assertEqual(pending["launch_id"], row["launch_id"])
                self.assertEqual(pending["reserved_slots"], row["slots"])
                self.assertEqual(self.occupied(), row["slots"])
                self.assertFalse(self.writer.delivery_revoked())
        finally:
            supervisor.close()
        execute.assert_called_once()
        self.assertEqual(self.occupied(), 0)

    def test_cli_check_queue_drains_all_claimed_work_without_revocation(self):
        runtime, config = self.production_fixture()
        rows = [self.register(configuration=config) for _ in range(2)]
        started, draining, proceed = Event(), Event(), Event()
        executed = []
        prepare = TaskSupervisorStore.prepare
        drain = DatabaseSupervisor.drain

        def delayed_prepare(writer, *args, **kwargs):
            started.set()
            if not proceed.wait(15):
                raise TimeoutError
            return prepare(writer, *args, **kwargs)

        def run(worker, grant, inputs):
            executed.append(grant.launch_id)
            raise ValueError("test exit")

        def retiring(supervisor, **kwargs):
            draining.set()
            return drain(supervisor, **kwargs)

        def application(arguments, **kwargs):
            return database_application(arguments, runtime=runtime, environment=self.env, **kwargs)

        with (ThreadPoolExecutor(max_workers=1) as pool,
              patch("alpha_research.application.cli.database_application", side_effect=application),
              patch("alpha_research.application.database_research.ResearchWorker.run", run),
              patch.object(TaskSupervisorStore, "prepare", delayed_prepare),
              patch.object(DatabaseSupervisor, "drain", retiring)):
            command = pool.submit(run_application, SimpleNamespace(command="check-queue"), [])
            try:
                self.assertTrue(started.wait(10))
                self.assertTrue(draining.wait(10))
                self.assertFalse(command.done())
            finally:
                proceed.set()
            command.result(timeout=15)
        self.assertCountEqual(executed, [row["launch_id"] for row in rows])
        self.assertEqual(self.occupied(), 0)

    def test_task_stop_revokes_only_its_generation_and_does_not_wait_for_delivery(self):
        rows = [self.register() for _ in range(2)]
        launched = {row["task_id"]: Event() for row in rows}
        permits, release = {}, Event()

        def execute(grant, inputs):
            gate = supervisor.delivery_for(grant)
            permits[grant.task_id] = gate
            with gate.handoff("model", grant.task_id) as allowed:
                if allowed:
                    launched[grant.task_id].set()
                    release.wait(15)
            raise ValueError("test exit")

        with closing(DatabaseSupervisor(self.reader, self.writer, "owner", execute)) as supervisor:
            supervisor.dispatch()
            first, second = (row["task_id"] for row in rows)
            try:
                self.assertTrue(all(event.wait(10) for event in launched.values()))
                supervisor.stop(first, launch_id=rows[0]["launch_id"])
                with permits[first].handoff("model", "next") as allowed:
                    self.assertFalse(allowed)
                self.assertEqual(permits[first].inflight(), (dict(kind="model", reference=first),))
                with permits[second].handoff("model", "next") as allowed:
                    self.assertTrue(allowed)
                with permits[second].handoff("model", "next") as repeated:
                    self.assertFalse(repeated)
            finally:
                release.set()
            self.assertEqual(supervisor.wait(first)["status"], "stopped")
            self.assertTrue(supervisor.wait(second)["closed_at"])


class LaunchHandoffTests(TestCase):
    def test_cli_wait_keeps_initial_receipt_and_observed_generation(self):
        app = Mock()
        original = dict(accepted=True, operation_id="op", initial_launch_id="old", accepted_at="time",
                        request_sha256="digest", request_kind="run-super")
        app.start.return_value = dict(original, launch_id="old", task_id="task")
        observed = dict(task_id="task", launch_id="old", status="completed")
        app.supervisor.wait.return_value = observed
        with patch("alpha_research.application.cli.database_application", return_value=nullcontext(app)):
            reply = run_application(SimpleNamespace(command="run-super", lead="a", executor="b"), [])
        self.assertEqual(reply, {**original, **observed, "current": observed})

    def test_late_thread_cannot_claim_revoked_start(self):
        invoke = Mock()
        deferred = []
        def broken(*, name, target):
            deferred.append(target)
            return Mock(start=Mock(side_effect=OSError()))
        with patch("alpha_research.application.launch_handoff.Thread", side_effect=broken):
            self.assertFalse(Handoff().start("unstarted", invoke))
        deferred[0]()
        invoke.assert_not_called()
