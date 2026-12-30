"""Independent field diagnostics. Only the original probe groups can be recovered."""

from alpha_research.application.probe_execution import execute_probes
from alpha_research.application.research_execution import ResearchExecution, new_id
from alpha_research.domain.task_execution import TaskStorageError


class PrestudyResearchRun(ResearchExecution):
    def start(self):
        self.check_stop()
        self.prepare_catalogs()
        return self.probes()

    def recover_position(self, batch, scope):
        if (not scope or scope["parent_research_id"] or self.inputs["command"] != "prestudy"
                or batch["status"] not in {"running", "pending"}):
            raise TaskStorageError("RECOVERY_TARGET_CHANGED")
        return self.probes(self.schedule.redispatch(self.grant, batch, dispatch_id=new_id()))

    def probes(self, batch=None):
        operation = {"collect": self.collect}
        if batch is None:
            batch = self.schedule.prestudy(self.grant, batch_id=new_id(), dispatch_id=new_id(), platform_run_id=new_id())
            operation = {"simulate": self.simulate}
        return execute_probes(self.grant, batch, facts=self.groups.context(self.grant, batch), config=self.config,
                              plan=self.inputs["plan"], limit=self.inputs["expression_limit"], namespace=self.account_namespace(),
                              claim_probe=self.groups.claim_probe, close_probe=self.groups.close_probe,
                              complete=self.schedule.complete, change=self.schedule.change, check_stop=self.check_stop,
                              **operation)
