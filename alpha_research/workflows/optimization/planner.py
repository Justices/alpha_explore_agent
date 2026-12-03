"""Evidence-based proposal construction for an independently locked source Alpha."""

from alpha_research.agents.decisions import DecisionIdentity, DecisionRequest
from dataclasses import dataclass
import json
from pathlib import Path
from alpha_research.state.store import atomic_write_json
from alpha_research.expressions.validator import validate, regular_operator_names
from alpha_research.expressions.super_alpha import validate_super_expressions
from alpha_research.workflows.optimization.contracts import (
    OptimizationError,
    _fields,
    _digest,
    _prior_optimization_findings,
)
from alpha_research.domain.events import emit_execution_event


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
    def __init__(self, *, state_root, records, knowledge, recorder):
        self.state_root = Path(state_root).resolve()
        self.records = records
        self.knowledge = knowledge
        self.recorder = recorder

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
        store = self.records
        prior_optimization_findings = _prior_optimization_findings(store, source_info)
        context = {
            "objective": objective,
            "source_alpha": details,
            "source_type": family,
            "source_fields": source_fields,
            "verified_dataset_id": dataset_id,
            "prior_optimization_findings": prior_optimization_findings,
            "live_operator_catalog": operators,
        }
        if selection_evidence is not None:
            context["dataset_attribution_selection_reason"] = selection_evidence
        if ppa_profile:
            context["ppa_expression_limits"] = {"operators": 8, "fields": 3}
        pack = knowledge.build_pack("optimize_alpha", context)
        pack_path = (
            root
            / "state"
            / "research_v1_1"
            / "optimization"
            / f"{run_id}_knowledge.json"
        )
        atomic_write_json(pack_path, pack)
        emit_execution_event(
            execution_context,
            "optimization.knowledge_pack_persisted",
            research_id=research_id,
            run_id=run_id,
            knowledge_pack_ref=str(pack_path),
            dataset_id=dataset_id,
        )
        recorder = self.recorder
        identity = DecisionIdentity.for_research(research_id)
        proposal = (
            _decision := recorder.invoke(
                DecisionRequest.create(
                    "optimize_alpha",
                    {**context, "knowledge_pack": pack},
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
            any(
                row.get("candidate_definition_sha256") == candidate_definition_sha256
                for row in prior_optimization_findings
            ),
        )
