"""Select the workflow at the authorized worker boundary."""

from alpha_research.agents.model_contracts import ProviderRequest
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
    def __init__(self, catalog, reader, configuration, profiles, execution, model_factory, *, knowledge=None):
        self.catalog, self.reader, self.configuration = catalog, reader, configuration
        self.profiles, self.execution, self.model_factory = profiles, execution, model_factory
        self.knowledge = knowledge

    def run(self, grant, inputs):
        config = inputs["configuration"]
        if inputs["workflow"] == "optimization":
            config = config["configuration"]
        model = None

        def check_stop():
            current = self.reader.inspect(grant.task_id)
            if (current["launch_id"] != grant.launch_id or current.get("stop_requested_at")
                    or self.reader.capacity()["stop_requested"]):
                raise TaskStorageError("TASK_STOPPED")
            return False

        def invoke(request, call_id):
            nonlocal model
            check_stop()
            if model is None:
                model = self.model_factory(config["model"])
            return model.complete(ProviderRequest.create(request.task, request.context, call_id=call_id))

        if inputs["mode"] == "profile":
            with self.profiles() as service:
                return service.run(grant, inputs["request"]["plan_sha256"], self.configuration.snapshot(None),
                                   invoke=invoke, check_stop=check_stop)
        with self.execution(config) as services:
            run_type = research_run_type(inputs['mode'])
            options = {'knowledge': self.knowledge} if run_type is RegularResearchRun else {}
            run = run_type(grant, inputs, config, self.catalog, *services, invoke, check_stop, **options)
            if inputs["command"] != "start":
                offset = 0
                while True:
                    rows = self.reader.batches(grant.task_id, offset=offset, limit=100)["rows"]
                    for batch in rows:
                        run.recover(batch)
                    if len(rows) < 100:
                        break
                    offset += len(rows)
                if inputs["command"] not in ("resume", "continue"):
                    return
            run.start()
