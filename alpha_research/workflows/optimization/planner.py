"""Evidence-based proposal construction for an independently locked source Alpha."""

from alpha_research.agents.decisions import DecisionIdentity, DecisionRequest
from dataclasses import dataclass
import json
from pathlib import Path
from alpha_research.expressions.validator import validate, regular_operator_names
from alpha_research.expressions.super_alpha import validate_super_expressions
from alpha_research.workflows.optimization.contracts import (
    OptimizationError,
    _fields,
    _digest,
)
from alpha_research.domain.events import emit_execution_event
from alpha_research.workflows.native_review import construct_reviewed_native, review_native


@dataclass(frozen=True)
class ValidatedOptimizationProposal:
    proposal_json: str
    research_json: str
    pack_path: Path
    proposal_sha256: str
    definition_sha256: str
    duplicate: bool

    @property
    def proposal(self):
        return json.loads(self.proposal_json)

    @property
    def research(self):
        return json.loads(self.research_json)


class OptimizationPlanner:
    def __init__(self, *, state_root, runs, history, knowledge, packs, recorder,
                 diagnostics, distiller, robustness_planner, research_knowledge=None, native_knowledge=None):
        self.state_root = Path(state_root).resolve()
        self.runs = runs
        self.history = history
        self.knowledge = knowledge
        self.packs = packs
        self.recorder = recorder
        self.diagnostics = diagnostics
        self.distiller = distiller
        self.robustness_planner = robustness_planner
        self.research_knowledge = research_knowledge
        self.native_knowledge = native_knowledge

    def construct(
        self,
        *,
        source,
        objective,
        research_id,
        run_id,
        ppa_profile,
        selection_evidence=None,
        execution_context=None,
        preparation_only=False,
        stopped=lambda: False,
    ):
        root = self.state_root
        resolved = source.materialize()
        source_info, details, settings = (
            resolved["info"],
            resolved["details"],
            resolved["settings"],
        )
        family, operators, dataset_id = (
            resolved["family"],
            resolved["operators"],
            resolved["dataset_id"],
        )
        fields, source_fields = resolved["fields"], resolved["source_fields"]
        source_expression = resolved["source_expression"]
        knowledge = self.knowledge
        feedback = self.history.optimization_review(
            source_info, baseline_details=details, effective_settings=settings,
            exclude_run_id=run_id,
        )
        prior_optimization_findings = feedback["findings"]
        source_diagnosis = self.diagnostics.analyze(
            verdict={"status": "SOURCE_SNAPSHOT", "failures": [],
                     "pending": ["full_candidate_audit_not_supplied"]}, details=details,
            yearly_stats=resolved.get("yearly_stats"),
        )
        context = {
            "objective": objective,
            "source_alpha": self.distiller.source_snapshot(details),
            "source_diagnosis": source_diagnosis,
            "source_snapshot_ref": source_info["snapshot_ref"],
            "yearly_stats_ref": resolved.get("yearly_stats_ref"),
            "source_type": family,
            "source_fields": source_fields,
            "verified_dataset_id": dataset_id,
            "prior_optimization_findings": prior_optimization_findings,
            "optimization_feedback": {key: value for key, value in feedback.items()
                                      if key not in {"definition_digests", "findings"}},
            "live_operator_catalog": operators,
        }
        if family == "regular":
            context["source_dataset_description"] = resolved.get("dataset_description")
            context["source_field_evidence"] = [
                {key: row[key] for key in ("id", "type", "description", "dataset", "coverage", "units", "updateFrequency")
                 if key in row} for row in fields if isinstance(row, dict) and row.get("id") in source_fields]
            context["robustness_plan"] = {
                **self.robustness_planner.plan(source_expression, operators),
                "source_properties_sha256": source_info["source_properties_sha256"],
                "effective_settings": settings,
            }
        report_path = root / "state" / "research_v1_1" / "optimization" / f"{run_id}_research_diagnosis.json"
        self.runs.write_evidence(report_path, {"schema_version": 1, "source": source_info,
            "source_diagnosis": source_diagnosis, "optimization_feedback": feedback,
            "robustness_plan": context.get("robustness_plan")})
        context["research_diagnosis_ref"] = str(report_path)
        context["prior_optimization_findings"] = self.distiller.findings(prior_optimization_findings)
        if selection_evidence is not None:
            context["dataset_attribution_selection_reason"] = selection_evidence
        if ppa_profile:
            context["ppa_expression_limits"] = {"operators": 8, "fields": 3}
        pack = knowledge.build_pack("optimize_alpha", context)
        if not preparation_only and not (execution_context and execution_context.controlled):
            hints = {}
            if self.research_knowledge is not None and family == "regular" and dataset_id:
                from alpha_research.simulation.ports import CaseBinding
                hints["dataset"] = self.research_knowledge.capture(
                    scope=settings, dataset_id=dataset_id, binding=CaseBinding(run_id, run_id),
                    fields=[row for row in fields if row["id"] in source_fields])
            if self.native_knowledge is not None:
                hints["historical"] = self.native_knowledge.capture(
                    scope=settings, family=family, source_alpha_id=source_info.get("alpha_id"))
            hints = {key: value for key, value in hints.items() if value["items"]}
            if hints:
                enriched = {**context, "optional_cognition": hints,
                            "optional_cognition_instruction": "Advisory only; preserve source identity and platform constraints."}
                if len(json.dumps({**enriched, "knowledge_pack": pack}, ensure_ascii=False).encode("utf-8")) < 110000:
                    context = enriched
        identity = DecisionIdentity.for_research(research_id)
        pack_path = Path(self.packs.retain(pack, identity=identity)["source_ref"])
        emit_execution_event(
            execution_context,
            "optimization.knowledge_pack_persisted",
            research_id=research_id,
            run_id=run_id,
            knowledge_pack_ref=str(pack_path),
            dataset_id=dataset_id,
        )
        recorder = self.recorder
        def construct(revision):
            proposal = (
                _decision := recorder.invoke(
                    DecisionRequest.create(
                        "optimize_alpha",
                        {**context, "knowledge_pack": pack, **revision},
                        knowledge_pack_ref=str(pack_path),
                        identity=identity,
                    )
                )
            ).decision
            emit_execution_event(
                execution_context,
                "optimization.proposal_generated",
                research_id=research_id,
                run_id=run_id,
                model_session_id=_decision.identity.session_id,
                model_call_id=_decision.call_id,
                proposal_sha256=_digest(proposal),
                knowledge_pack_ref=str(pack_path),
                prior_optimization_finding_count=len(prior_optimization_findings),
            )
            for key in ("rationale", "hypothesis", "failure_criterion"):
                if not isinstance(proposal.get(key), str) or not proposal[key].strip():
                    raise OptimizationError(f"optimization proposal lacks {key}")
            if not isinstance(proposal.get("changes"), list) or not proposal["changes"]:
                raise OptimizationError("optimization changes are missing")
            self._validate_experiment(proposal.get("experiment"), context)
            if family == "regular":
                expression = proposal.get("expression")
                if not isinstance(expression, str) or not expression.strip():
                    raise OptimizationError("Regular candidate expression is missing")
                if expression.strip() == source_expression.strip():
                    raise OptimizationError(
                        "Regular candidate repeats the source expression"
                    )
                if not set(_fields(expression)) <= set(source_fields):
                    raise OptimizationError(
                        "candidate introduced fields outside the source"
                    )
                catalog = {}
                for row in fields:
                    if isinstance(row, dict) and row.get("id") in source_fields:
                        owner = row.get("dataset")
                        owner = owner.get("id") if isinstance(owner, dict) else owner
                        catalog[row["id"]] = {"dataset": owner, "type": row.get("type")}
                verdict = validate(
                    expression,
                    dataset_id,
                    catalog,
                    regular_operator_names(operators),
                    operator_definitions=operators,
                    relationship_evidence=(proposal.get("research") or {}).get("relationship_evidence")
                    if isinstance(proposal.get("research"), dict) else None,
                )
                if verdict["verdict"] != "PASS" or not verdict["fields"]:
                    raise OptimizationError("Regular candidate failed local validation")
                if ppa_profile and (
                    verdict["operator_count"] > 8 or len(verdict["fields"]) > 3
                ):
                    raise OptimizationError(
                        "Regular candidate exceeds the PPA expression limits"
                    )
                research = proposal.get("research")
                if not isinstance(research, dict):
                    raise OptimizationError(
                        "Regular candidate research evidence is missing"
                    )
            else:
                selection, combo = proposal.get("selection"), proposal.get("combo")
                validate_super_expressions(selection, combo, operators)
                research = {
                    key: proposal[key]
                    for key in ("hypothesis", "rationale", "failure_criterion")
                }
            proposal.pop("economic_review", None)
            return proposal, research
        try:
            proposal, research = construct_reviewed_native(
                construct, lambda proposal: review_native(
                    recorder, identity, workflow="optimization_" + family,
                    proposal=proposal, settings=settings,
                    evidence={**context, "source_properties_sha256": source_info["source_properties_sha256"]},
                    knowledge_pack=pack, pack_path=pack_path),
                review_required=not preparation_only and (
                    execution_context is None or not execution_context.controlled),
                stopped=stopped)
        except ValueError as exc:
            raise OptimizationError(str(exc)) from exc
        emit_execution_event(
            execution_context,
            "optimization.proposal_validated",
            research_id=research_id,
            run_id=run_id,
            source_type=family,
            dataset_id=dataset_id,
            validation_status="PASS",
            source_fields_count=len(source_fields),
        )
        proposal_sha256 = _digest(proposal)
        candidate_definition_sha256 = _digest(
            {
                "source_properties_sha256": source_info["source_properties_sha256"],
                "source_type": family,
                "settings": settings,
                "expression": proposal.get("expression")
                if family == "regular"
                else None,
                "selection": proposal.get("selection") if family == "super" else None,
                "combo": proposal.get("combo") if family == "super" else None,
            }
        )
        return ValidatedOptimizationProposal(
            json.dumps(proposal, ensure_ascii=False, allow_nan=False),
            json.dumps(research, ensure_ascii=False, allow_nan=False),
            pack_path,
            proposal_sha256,
            candidate_definition_sha256,
            candidate_definition_sha256 in feedback["definition_digests"],
        )

    @staticmethod
    def _validate_experiment(experiment, context):
        if not isinstance(experiment, dict):
            raise OptimizationError("optimization experiment is required")
        if experiment.get("target_category") not in {"performance", "correlation", "robustness", "investigate"}:
            raise OptimizationError("optimization experiment target category is invalid")
        for key in ("expected_effect", "acceptable_tradeoffs", "falsification"):
            if not isinstance(experiment.get(key), str) or not experiment[key].strip():
                raise OptimizationError(f"optimization experiment lacks {key}")
        refs = experiment.get("evidence_refs")
        if (not isinstance(refs, list) or not refs
                or any(not isinstance(ref, str) or ref not in {
                    "source_alpha", "source_diagnosis", "optimization_feedback",
                    "prior_optimization_findings", "robustness_plan"} or not context.get(ref) for ref in refs)):
            raise OptimizationError("optimization experiment evidence references are invalid")
