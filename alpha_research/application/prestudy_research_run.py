"""Independent field diagnostics. Only the original probe groups can be recovered."""

from uuid import uuid4

from alpha_research.application.probe_execution import execute_probes
from alpha_research.domain.task_execution import TaskStorageError


class PrestudyResearchRun:
    def __init__(self, grant, inputs, config, *, schedule, prepare_catalogs, context, claim_probe, close_probe,
                 account_namespace, check_stop, collect=None, simulate=None):
        self.grant, self.inputs, self.config = grant, inputs, config
        self.schedule, self.prepare_catalogs, self.context = schedule, prepare_catalogs, context
        self.claim_probe, self.close_probe = claim_probe, close_probe
        self.account_namespace, self.check_stop = account_namespace, check_stop
        self.collect, self.simulate = collect, simulate

    def start(self):
        self.check_stop()
        self.prepare_catalogs()
        return self.probes()

    def recover_position(self, batch, scope):
        if (not scope or scope["parent_research_id"] or self.inputs["command"] != "prestudy"
                or batch["status"] not in {"running", "pending"}):
            raise TaskStorageError("RECOVERY_TARGET_CHANGED")
        return self.probes(self.schedule.redispatch(self.grant, batch, dispatch_id=uuid4().hex))

    def probes(self, batch=None):
        if batch is None:
            batch = self.schedule.prestudy(self.grant, batch_id=uuid4().hex, dispatch_id=uuid4().hex, platform_run_id=uuid4().hex)
        return execute_probes(self.grant, batch, facts=self.context(self.grant, batch), config=self.config,
                              plan=self.inputs["plan"], slots=self.inputs["slots"],
                              limit=self.inputs["expression_limit"], namespace=self.account_namespace(),
                              claim_probe=self.claim_probe, close_probe=self.close_probe,
                              complete=self.schedule.complete, change=self.schedule.change, check_stop=self.check_stop,
                              simulate=self.simulate, collect=self.collect)
