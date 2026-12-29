"""Exercise the campaign allocator, dispatch evidence and cross-generation recovery."""

from uuid import uuid4

from alpha_research.application.database_schedule import continuation_checkpoint
from alpha_research.domain.requests import RegularRequest
from alpha_research.domain.task_execution import TaskStorageError
from tests.database_case import resolved
from tests.simulation_case import SimulationCase


class CampaignCase(SimulationCase):
    def plan(self, datasets=("demo",), *, limit=1, universes=("TOP",), slots=2, **overrides):
        self.version = self.seed(datasets, universes=universes)
        options = dict(
            max_batches=limit, dataset_ids=datasets, universe=universes[0] if len(universes) == 1 else None
        )
        self.request = resolved(RegularRequest("campaign", "USA", **{**options, **overrides}))
        self.task, self.grant = self.start(self.register(slots=slots))
        self.scope = self.schedule.freeze_scope(self.grant)
        return self.scope["items"]

    def reserve(self, index=1, *, hold=False):
        return self.schedule.reserve(self.grant, batch_id=f"B{index}", hold=hold)

    def page(self, **options):
        return self.reader.batches(self.task["task_id"], **options)

    def change(self, batch, status="failed", reason="technical"):
        return self.schedule.change(self.grant, batch, status=status, reason=reason)

    def next_denied(self, index=2):
        with self.assertRaises(TaskStorageError) as failure:
            self.reserve(index)
        return failure.exception

    def open_first(self, **options):
        self.plan(**options)
        self.first = self.reserve()
        self.batch = self.dispatch(self.grant, self.first, self.version)
        return self.batch

    def restart(self, held=False, **options):
        opened = self.open_first(**options)
        pending = self.change(
            opened, "held" if held else "pending", "NO_SUBMISSION" if held else "worker lost"
        )
        previous = self.grant
        closed = self.finish(self.task, "partial" if held else "unresolved")
        self.lease = uuid4()
        self.task, self.grant = self.start(self.writer.requeue(closed, action_id=uuid4().hex, command="resume"))
        self.assertEqual(self.schedule.freeze_scope(self.grant), self.scope)
        if held:
            pending = self.schedule.change(self.grant, pending, status="reserved")
        with self.assertRaises(TaskStorageError):
            self.schedule.redispatch(previous, pending, dispatch_id="stale")
        resumed = self.schedule.redispatch(self.grant, pending, dispatch_id="dispatch2")
        for field in ("pool_id", "attempt_no", "batch_id", "started_at", "research_id"):
            self.assertEqual(resumed[field], opened[field], field)
        self.assertNotEqual(resumed["execution_id"], opened["execution_id"])
        return resumed

    def rotations(self, datasets=("demo", "other"), limit=2):
        self.plan(datasets, limit=limit)
        attempts = []
        for i in range(len(datasets) * limit):
            row = self.reserve(i + 1)
            self.change(row)
            attempts.append(row)
        self.next_denied(len(attempts) + 1)
        return attempts

    def continuous_round(self):
        self.request = resolved(RegularRequest("continuous", "USA", universe="TOP", continuous=True))
        self.submit()
        self.complete()
        self.again()
        self.groups.verify_tags(self.grant, "one")
        self.schedule.complete(
            self.grant,
            self.batch,
            cursor=1,
            report={"generation_complete": True, "generation_outcome": "admitted_families"},
        )
        following = self.reserve(2)
        self.assertEqual(following["round_no"], 2)
        self.assertEqual(following["combination_id"], self.batch["combination_id"])
        return following

    def progress(self, **options):
        window = {
            "recent": [],
            "pending": [],
            "blocked": [],
            "isolated": [],
            "after_attempt": 1,
            "next_combinations": ["combination"],
            **options,
        }
        return continuation_checkpoint(window)

    def stopped(self):
        self.task, self.grant = self.start()
        self.stopped_task = self.writer.stop(self.task, reason="user stop")
        self.assertTrue(self.stopped_task["session_stop_at"])
        with self.assertRaises(TaskStorageError):
            self.schedule.freeze_scope(self.grant)
        return self.stopped_task

    def stale(self, **changes):
        task = self.register()
        with self.assertRaises((TaskStorageError, ValueError)):
            self.claim({**task, **changes})
        self.assertEqual(self.reader.inspect(task["task_id"])["status"], "queued")
        self.assertEqual(self.occupied(), 0)

    def blocked(self, *, slots=2):
        from unittest.mock import patch
        import requests

        self.scenario(slots=slots)
        with patch.object(self.client, "request", side_effect=requests.ReadTimeout()):
            result = self.groups.submit(self.grant, self.stage())
        self.assertEqual(result["attempt_status"], "UNKNOWN")
        self.assertIsNotNone(result["marker_id"])
        return result

    def sibling(self, *, key="sibling", expression="z"):
        result = self.groups.submit(self.grant, self.stage(expression, key=key))
        self.assertEqual(result["attempt_status"], "SUBMITTED")
        return result

    def pending_model(self, *, lost=True):
        model, request, task, grant, batch = self.model_session()
        ticket = model.reserve(grant, batch, request, position="plan")
        if lost:
            model.confirm_unknown(ticket, reason="interrupted")
        totals = self.reader.model_totals(task["task_id"])
        self.assertEqual(totals["unknown" if lost else "in_flight"], 1)
        self.assertEqual(self.attempts(), 0)
        return ticket

    def first_diagnostic(self):
        self.scenario()
        self.probe = dict(
            dimension="nominal_coverage", parameter="raw", adapter="matrix", expression="rank(z)"
        )
        self.observation = self.groups.claim_probe(
            self.grant, self.batch, field_id="z", probe=self.probe, settings=self.settings
        )
        self.assertEqual(self.observation["status"], "IN_FLIGHT")
        variant = dict(self.variant(), observation_id=self.observation["observation_id"])
        group = self.publish(variants=[variant], diagnostic=True)
        return self.groups.charge(
            self.grant, self.batch, self.groups.prepare(self.grant, self.batch, group)
        )
