"""Regular research lifecycle across a campaign, bounded case or single batch."""

from alpha_research.workflows.regular.batch_context import BatchSpec
from alpha_research.domain.requests import RegularRequest
from alpha_research.workflows.outcomes import (
    campaign_outcome,
    case_outcome,
    batch_outcome,
)


class RegularWorkflow:
    def __init__(self, *, campaigns, cases, batches, recovery, execution_context=None):
        self.campaigns = campaigns
        self.cases = cases
        self.batches = batches
        self.recovery = recovery
        self.execution_context = execution_context

    def execute(self, session):
        request = session.request
        if not isinstance(request, RegularRequest):
            raise ValueError("Regular workflow requires a Regular request")
        if request.mode == "campaign":
            return campaign_outcome(
                self.campaigns.execute(
                    **request.campaign_arguments(),
                    execution_context=self.execution_context,
                )
            )
        dataset = request.dataset_ids[0] if request.dataset_ids else None
        if request.mode == "field_prestudy":
            return batch_outcome(self.batches.execute(BatchSpec(request.objective,
                dataset_id=dataset, research_id=session.identity.research_id, field_research=True,
                expected_category=request.category,
                fixed_scope={"region": request.region, "delay": request.delay, "universe": request.universe},
                prestudy_offset=request.prestudy_offset, prestudy_count=request.prestudy_count,
                prestudy_fields=request.prestudy_fields, missing_probes=request.missing_probes,
                diagnostic_limit=request.max_simulations), execution_context=self.execution_context))
        if request.mode == "case":
            return case_outcome(
                self.cases.run_case(
                    request.objective,
                    request.max_batches,
                    dataset_id=dataset,
                    research_id=session.identity.research_id,
                    diagnosis_id=request.diagnosis_id,
                    remedy_id=request.remedy_id,
                    allow_remedy_round_overrun=request.allow_remedy_round_overrun,
                    ppa_profile=request.ppa_profile,
                ),
                request,
            )
        return batch_outcome(
            self.batches.execute(
                BatchSpec(
                    request.objective,
                    dataset_id=dataset,
                    research_id=session.identity.research_id,
                    diagnosis_id=request.diagnosis_id,
                    remedy_id=request.remedy_id,
                    allow_remedy_round_overrun=request.allow_remedy_round_overrun,
                    ppa_profile=request.ppa_profile,
                ),
                execution_context=self.execution_context,
            )
        )

    def resume(self, session, recovery):
        if recovery.kind in {"campaign", "attribution"}:
            return campaign_outcome(
                self.campaigns.execute(
                    **session.request.campaign_arguments(),
                    resume_campaign_id=recovery.target,
                    **({"attribution_only": True} if recovery.kind == "attribution" else {}),
                    execution_context=self.execution_context,
                )
            )
        result = self.recovery.recover(recovery)
        return (
            campaign_outcome(result)
            if "campaign_id" in result
            else batch_outcome(result)
        )
