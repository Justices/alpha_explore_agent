"""Independent deterministic field diagnostics; never proposes production Alphas."""

from types import SimpleNamespace

from alpha_research.application.database_proposals import regular_settings
from alpha_research.application.research_execution import ResearchExecution, new_id
from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.workflows.regular.field_probe_plan import candidates, _fill_selection


class PrestudyResearchRun(ResearchExecution):
    def start(self):
        self.check_stop()
        self.prepare_catalogs()
        return self.prestudy()

    def prestudy(self, batch=None):
        grant = self.grant
        recovering = batch is not None
        if not recovering:
            batch = self.schedule.prestudy(grant, batch_id=new_id(), dispatch_id=new_id(), platform_run_id=new_id())
        facts = self.groups.context(grant, batch)
        settings = regular_settings(self.config, "Field diagnostic preparation", SimpleNamespace(identity=None),
                                    batch, facts, diagnostic=True)
        target = next(g for g in self.inputs["plan"]["request"]["groups"] if g["dataset_id"] == facts["dataset_id"])
        context = SimpleNamespace(scope=settings, fields=facts["fields"], dataset_id=facts["dataset_id"],
                                  memory_account_namespace=self.catalog.account.account_namespace(),
                                  operators={row["name"] for row in facts["operators"]}, operator_catalog=facts["operators"],
                                  field_diagnostics_contract="field_diagnostics_v3", field_prestudy=target,
                                  field_diagnostic_policy={"max_probes": self.inputs["expression_limit"]})
        entries = candidates(context)
        allowed = _fill_selection(context, entries)
        count, missing, observations = 0, False, []
        for probe, supported in entries:
            if not supported or (allowed is not None and probe["probe_key"] not in allowed):
                continue
            if count >= self.inputs["expression_limit"]:
                break
            self.check_stop()
            claim = self.groups.claim_probe(grant, batch, field_id=probe["field_id"], probe=probe, settings=settings)
            if claim["status"] in ("CLAIM_PENDING", "MISSING_ORIGINAL_CLAIM", "FAILED"):
                missing = True
                continue
            if claim["status"] == "IN_FLIGHT":
                identity = claim["observation_id"]
                if recovering:
                    if not claim["group_key"]:
                        missing = True
                        continue
                    try:
                        packet = self.collect(claim["group_key"])
                    except TaskStorageError as error:
                        if error.code not in {"PLATFORM_ACK_REQUIRED", "ORIGINAL_SENDER_PROOF_REQUIRED",
                                              "SIMULATION_RECONCILIATION_REQUIRED"}:
                            raise
                        count += 1
                        missing = True
                        continue
                    member = packet["group"]["members"][claim["member_no"] - 1]["variant"]
                    if packet["kind"] != "diagnostic" or member["observation_id"] != identity or member["name"] != probe["probe_key"]:
                        raise TaskStorageError("DIAGNOSTIC_RECEIPT_MISMATCH")
                else:
                    variant = dict(probe, name=probe["probe_key"], observation_id=identity)
                    self.simulate(batch, settings, [variant], diagnostic=True)
                claim = self.groups.close_probe(identity)
            observations.append({"observation_id": claim["observation_id"], "status": claim["status"],
                                 "field_id": probe["field_id"], "probe_key": probe["probe_key"],
                                 "reused_id": claim.get("reused_id")})
            if claim.get("unit_id"):
                count += 1
        if missing:
            raise TaskStorageError("DIAGNOSTIC_PLAN_INCOMPLETE")
        if not entries or not any(supported for _, supported in entries):
            raise TaskStorageError("NO_SUPPORTED_DIAGNOSTICS")
        self.schedule.complete(grant, batch, cursor=0, report={"observations": count, "probe_results": observations})

    def recover(self, batch):
        command, target = self.inputs["command"], self.inputs["target"]
        if command == "prestudy" and batch["batch_id"] != target:
            return
        if batch["status"] == "completed" or command == "attribution":
            return
        if command == "prestudy":
            current = self.schedule.redispatch(self.grant, batch, dispatch_id=new_id())
            return self.prestudy(current)
        if command not in ("resume", "continue"):
            return self.recover_original_groups(batch)
