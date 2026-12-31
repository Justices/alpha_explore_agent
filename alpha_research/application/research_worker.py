"""Select the workflow at the authorized worker boundary."""

from functools import partial

from alpha_research.application.database_model import model_delivery
from alpha_research.application.task_actions import FULL_RESEARCH_COMMANDS
from alpha_research.application.native_research_run import NativeResearchRun
from alpha_research.application.prestudy_research_run import PrestudyResearchRun
from alpha_research.application.recover_batch import original_batches, recover_intent, recover_member, recovery_scope
from alpha_research.application.regular_research_run import RegularResearchRun
from alpha_research.application.simulation_execution import SimulationResults, SimulationSubmission
from alpha_research.domain.task_execution import ResearchExit, TaskStorageError


def research_run_type(mode):
    if mode in ("campaign", "case", "batch"):
        return RegularResearchRun
    if mode in ("super", "optimization"):
        return NativeResearchRun
    if mode == "field_prestudy":
        return PrestudyResearchRun
    raise TaskStorageError("UNSUPPORTED_RESEARCH_MODE")


class ResearchWorker:
    def __init__(self, catalog, reader, configuration, profiles, execution, model_factory, *, qualify,
                 account_namespace, delivery, knowledge):
        self.knowledge = knowledge
        self._delivery = delivery
        self.qualify, self.account_namespace = qualify, account_namespace
        self.catalog, self.reader, self.configuration = catalog, reader, configuration
        self.profiles, self.execution, self.model_factory = profiles, execution, model_factory

    def run(self, grant, inputs):
        result = self._dispatch(grant, inputs)
        if isinstance(result, ResearchExit):
            return result
        return ResearchExit("research finished" if inputs["command"] == "start" else "recovery finished")

    def _dispatch(self, grant, inputs):
        command = inputs["command"]
        mode = inputs["mode"]
        if command == "reconcile" or (mode == "profile" and command not in ("start", "resume")):
            raise TaskStorageError("OBSERVATION_ONLY")
        if (command in ("resume", "continue", "attribution") and mode not in ("campaign", "profile")
                or command == "batch" and mode == "field_prestudy"
                or command == "prestudy" and mode != "field_prestudy"):
            raise TaskStorageError("RECOVERY_AUTHORIZATION_REQUIRED")
        config = inputs["configuration"]
        if inputs["workflow"] == "optimization":
            config = config["configuration"]
        delivery = self._delivery(grant)

        def check_stop():
            current = self.reader.inspect(grant.task_id)
            capacity = self.reader.capacity()
            if (delivery.revoked()
                    or current["launch_id"] != grant.launch_id or current.get("stop_requested_at")
                    or capacity["stop_requested"] or not capacity["reconciled"] or not capacity["capacity_valid"]):
                raise TaskStorageError("TASK_STOPPED")
            return False

        if mode == "profile":
            invoke = model_delivery(self.model_factory, config, check_stop, delivery.handoff)
            with self.profiles() as service:
                return service.run(grant, inputs["request"]["plan_sha256"], self.configuration.snapshot(None),
                                   invoke=invoke, check_stop=check_stop)
        with self.execution(config, inputs, delivery) as (schedule, groups, calls, reviews):
            assess = partial(reviews.assess_members, collect=self.qualify, active=check_stop) if reviews else None
            scope = recovery_scope(grant, inputs) if command in ("batch", "prestudy") else None
            if scope and scope["steps"] in (["tag"], ["review"]):
                action = {"tag": groups.verify_tags} if scope["steps"] == ["tag"] else {"assess": assess}
                return recover_member(grant, scope, read=groups.read, check_stop=check_stop, **action)
            if command == "intent":
                batches = original_batches(grant.task_id, self.reader.batches, None)
                return recover_intent(grant, batches, inputs["target"], read=groups.read, submit=groups.submit,
                                      reconcile=groups.reconcile, check_stop=check_stop,
                                      read_source=self.catalog.source if mode == "optimization" else None)

            full = command in FULL_RESEARCH_COMMANDS
            steps = scope["steps"] if scope else ()
            can_collect = full or "reconcile" in steps
            results = SimulationResults(
                read=groups.read, context=groups.context if full or command == "prestudy" else None,
                reconcile=groups.reconcile if can_collect else None,
                verify_tags=groups.verify_tags if full or "tag" in steps else None,
                check_stop=check_stop, wait_seconds=config["exec"]["multisim_wait_threshold_s"] if can_collect else None)
            submission = SimulationSubmission(
                groups, check_stop=check_stop, collect=results.collect,
                pending_groups=lambda: self.reader.inspect(grant.task_id)["pending_groups"],
            ) if full else None
            run_type = research_run_type(mode)
            if run_type is PrestudyResearchRun:
                run = run_type(grant, inputs, config, schedule=schedule, check_stop=check_stop,
                               prepare_catalogs=self.catalog.prepare_catalogs, context=results.context,
                               claim_probe=groups.claim_probe, close_probe=groups.close_probe,
                               account_namespace=self.account_namespace,
                               simulate=partial(submission.simulate, grant) if full else None,
                               collect=None if full else partial(results.collect, grant))
            else:
                evaluate = None
                if calls:
                    invoke = model_delivery(self.model_factory, config, check_stop, delivery.handoff)
                    evaluate = partial(calls.evaluate, invoke=invoke)
                options = {}
                if run_type is RegularResearchRun:
                    options.update(read_decision=calls.recorded if calls else None,
                                   knowledge=self.knowledge if full else None)
                run = run_type(grant, inputs, config, catalog=self.catalog, schedule=schedule, results=results,
                               assess=assess, check_stop=check_stop, submission=submission,
                               evaluate=evaluate, **options)
            if scope and scope["parent_research_id"]:
                return run.recover_position(None, scope)
            if command != "start":
                for batch in original_batches(grant.task_id, self.reader.batches, scope):
                    run.recover_position(batch, scope)
            if full:
                return run.start()
