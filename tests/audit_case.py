"""Review a recorded simulation and inspect the bound current evaluation through SQL."""
from datetime import datetime, timezone
from uuid import uuid4

from alpha_research.application.task_composition import open_database_reviews, open_feedback_review, open_knowledge_journal
from alpha_research.config import default_config
from alpha_research.qualification.contracts import QualificationEvidence
from tests.database_case import feedback_request
from tests.simulation_case import SimulationCase


def review_references(packet, ordinal, review_id, namespace, details, refs):
    from alpha_research.qualification.applicability import classify, projection

    row = packet["results"][ordinal - 1]
    rule = classify(details, packet["kind"])
    snapshot = dict(at=refs.get("started_at"), details=details, applicability=rule, digest=projection(details, rule))
    return dict(dict(result_id=row["result_id"], readback_id=packet["readback_id"], snapshots=[snapshot],
                     review_id=str(review_id), workflow=packet["kind"], account_namespace=namespace), **refs)


def synthetic_ra_rules(family="REGULAR"):
    from unittest.mock import patch
    from alpha_research.qualification.applicability import APPROVED_RULES, RA_CHECK_NAMES

    rule = dict(reference="synthetic-RA-v1", required=["LOW_SHARPE"],
                excluded=sorted(RA_CHECK_NAMES - {"LOW_SHARPE"}))
    return patch.dict(APPROVED_RULES, {
        (workflow, family, region, 1): rule for region in ("USA", "GLB")
        for workflow in ("regular", "super", "optimization")
    })


def goal_audit(case, runtime, family):
    """Only the offline collector is replaced. Exercise the real review, policy and evidence stores."""
    case.enterContext(synthetic_ra_rules(family))

    def collect(packet, index, limit, peers, *, active):
        active()
        row = packet["results"][index]
        detail = case.alphas["/alphas/" + row["alpha_id"]]
        checked = datetime.now(timezone.utc).isoformat()
        refs = review_references(packet, index+1, None, case.namespace, detail,
            dict(started_at=checked, checked_at=checked, local_self_correlation=AuditCase.local(limit=limit)))
        return dict(details=detail, correlations={"prod": .2, "self": .3}, pairwise=dict.fromkeys(peers, .1),
                    expected_pairwise_ids=list(peers), evidence_refs=refs)

    runtime.qualification = collect


class AuditCase(SimulationCase):
    def setUp(self):
        super().setUp()
        self.review_inputs = {}
        self.enterContext(synthetic_ra_rules())

    def observed(self, *, checks="PASS", sharpe=2.1, finish=False):
        self.submit()
        metrics={"sharpe":sharpe,"fitness":1.4,"sharpe_2y":2.0,"turnover":.25,"margin":.001,
                 "checks":[{"name":"LOW_SHARPE","result":checks}] if checks else []}
        self.complete(**{"is":metrics})
        self.again()
        self.record=self.groups.verify_tags(self.grant,"one")
        self.detail=self.alphas["/alphas/AA"]
        self.result_id=self.record["results"][0]["result_id"]
        self.env["ALPHA_RESEARCH_DB_REVIEW_DSN"]=self.dsn+" user=task_review"
        self.review=self.open_review()
        if finish:
            self.attributed()
            self.finish(self.task,"completed")
        return self.record

    def open_review(self,**gate):
        config=default_config()
        config["gate"].update(gate)
        return self.enterContext(open_database_reviews(configuration=config,environment=self.env))

    def evidence(self, *, review_id=None, ordinal=1, **changes):
        local=self.local()
        if review_id is not None:
            changes["evidence_refs"] = review_references(self.record, ordinal, review_id, self.namespace,
                changes.get("details", self.detail), changes.get("evidence_refs", {}))
        return QualificationEvidence.collect(**{**dict(workflow="regular",alpha_id="AA",
            candidate_ref=self.record["results"][ordinal-1]["result_id"],source_ref=self.record["readback_id"],details=self.detail,
            correlations={"prod":.2,"self":.3},pairwise={},expected_pairwise_ids=[],
            evidence_refs={"local_self_correlation":local}),**changes})

    @staticmethod
    def local(value=.25, **changes):
        return dict({"limit":.7,"value":value,"comparison_count":2,"window_years":4,"status":"pass","complete":True},**changes)

    def assess(self, *, review_id=None, checked=False, **changes):
        review_id = review_id or uuid4()
        refs = dict(changes.pop("evidence_refs", {"local_self_correlation": self.local()}))
        if review_id not in self.review_inputs:
            basis = self.review.basis(self.record, 1, review_id=review_id)["basis"]
            self.review_inputs[review_id] = basis, datetime.now(timezone.utc).isoformat()
        basis, started = self.review_inputs[review_id]
        refs.setdefault("started_at", refs.get("checked_at", started))
        if checked:
            refs.setdefault("checked_at", started)
        return self.review.assess(self.record, 1, self.evidence(review_id=review_id, evidence_refs=refs, **changes),
                                  review_id=review_id, basis=basis)

    def check(self, row, **changes):
        from datetime import timedelta

        return {**{k:row[k] for k in ("review_id","evidence_sha")},"verified":True,
                "valid_until":(datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat(), **changes}

    def open_feedback(self):
        self.env["ALPHA_RESEARCH_DB_REVIEW_DSN"] = self.dsn + " user=task_review"
        return self.enterContext(open_feedback_review(environment=self.env))

    def feedback(self):
        self.drive_native(True)
        self.inbox_service = self.open_feedback()
        self.result_id = self.inbox_service.inbox()["items"][0]["result_id"]
        self.draft = self.inbox_service.advisory_proposal(self.result_id)
        self.target = feedback_request(self.result_id, self.draft)
        return self.draft

    def accept_feedback(self):
        return self.inbox_service.accept(dict(self.target, review_note="Reviewed synthetic observations"))

    def journal(self):
        self.env["ALPHA_RESEARCH_DB_REVIEW_DSN"]=self.dsn+" user=task_review"
        return self.enterContext(open_knowledge_journal(environment=self.env))

    def remedy(self, *, complete=True, evidence=None):
        from alpha_research.knowledge.remedies import RemedyRepository

        if complete:
            self.observed(finish=True)
            self.assess()
            evidence=[dict(batch_id=self.record["batch_id"],alpha_id="AA",measured_change="turnover 0.42 to 0.25")]
        self.rules=RemedyRepository(self.journal())
        self.facts={"field_catalog":{"field_a":{"updateFrequency":"Daily"}}}
        return self.rules.add_remedy(dict(remedy_id="R-TEST",applies_to=["S_TURNOVER_HI"],preconditions=self.facts,
            action="smooth the field",rationale="reduce sparse jumps",expected_effect="lower turnover",evidence=evidence))

    def verify_remedy(self):
        return self.rules.review_remedy("R-TEST","verified",reviewer="researcher",reason="evidence reviewed")

    def attributed(self):
        from alpha_research.agents.decisions import DecisionRequest
        from alpha_research.agents.model_contracts import ProviderResponse
        self.closed_batch=self.schedule.complete(self.grant,self.batch,cursor=1,
            report={"generation_complete":True,"generation_outcome":"admitted_families"})
        for part in self.record["parts"]:
            request=DecisionRequest.create("attribute_results",{"part":part["manifest"]},identity=self.decision.identity)
            ticket=self.model.reserve(self.grant,self.closed_batch,request,position=part["position_key"])
            self.model.settle(ticket,response=ProviderResponse.create({"summary":"recorded"}))
            self.assertTrue(self.model.adopt_attribution(ticket)["adopted"])
        scope = self.schedule.complete_scope(self.grant,self.closed_batch)
        if "context" in scope:
            request = DecisionRequest.create("review_dataset_results",scope["context"],identity=self.decision.identity)
            ticket = self.model.reserve(self.grant,dict(self.closed_batch,batch_id=None),request,position=scope["position"])
            self.model.settle(ticket,response=ProviderResponse.create(dict(selection=None,summary="Synthetic audit case",
                selection_reason="No optimization hypothesis in this fixture.")))
            self.schedule.dataset_selection(self.grant,self.closed_batch)
        return scope
