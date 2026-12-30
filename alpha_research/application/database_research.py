"""Select the workflow at the authorized worker boundary."""

from alpha_research.agents.model_contracts import ProviderRequest
from alpha_research.application.database_model import ModelDelivery
from alpha_research.application.native_research_run import NativeResearchRun
from alpha_research.application.prestudy_research_run import PrestudyResearchRun
from alpha_research.application.regular_research_run import RegularResearchRun
from alpha_research.domain.task_execution import TaskStorageError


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
                 account_namespace, delivery):
        self._delivery = delivery
        self.qualify, self.account_namespace = qualify, account_namespace
        self.catalog, self.reader, self.configuration = catalog, reader, configuration
        self.profiles, self.execution, self.model_factory = profiles, execution, model_factory

    def run(self, grant, inputs):
        command = inputs["command"]
        if command == "reconcile" or (inputs["mode"] == "profile" and command not in ("start", "resume")):
            raise TaskStorageError("OBSERVATION_ONLY")
        config = inputs["configuration"]
        if inputs["workflow"] == "optimization":
            config = config["configuration"]
        delivery = self._delivery(grant)
        model = None

        def check_stop():
            current = self.reader.inspect(grant.task_id)
            capacity = self.reader.capacity()
            if (delivery.revoked()
                    or current["launch_id"] != grant.launch_id or current.get("stop_requested_at")
                    or capacity["stop_requested"] or not capacity["reconciled"] or not capacity["capacity_valid"]):
                raise TaskStorageError("TASK_STOPPED")
            return False

        def complete(prepared, _):
            nonlocal model
            if model is None:
                model = self.model_factory(config["model"])
                check_stop()
            return model.complete(prepared)

        def prepare(request, call_id):
            return ProviderRequest.create(request.task, request.context, call_id=call_id)

        invoke = ModelDelivery(check_stop, complete, prepare=prepare, handoff=delivery.handoff)
        if inputs["mode"] == "profile":
            with self.profiles() as service:
                return service.run(grant, inputs["request"]["plan_sha256"], self.configuration.snapshot(None),
                                   invoke=invoke, check_stop=check_stop)
        with self.execution(config, inputs, delivery) as build_run:
            run = build_run(grant, inputs, config, self.catalog, invoke=invoke, check_stop=check_stop,
                            qualify=self.qualify, account_namespace=self.account_namespace)
            if command != "start":
                run.recover(self.reader.batches)
            if command in ("start", "resume", "continue"):
                run.start()
