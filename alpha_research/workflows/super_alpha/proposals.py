"""Super proposal construction and validation using supplied native scope evidence."""

from alpha_research.agents.decisions import DecisionIdentity, DecisionRequest
from alpha_research.simulation.ports import CaseBinding, PlatformCasePort
from dataclasses import dataclass
from copy import deepcopy
from pathlib import Path
import hashlib
import json
from alpha_research.state.store import atomic_write_json
from alpha_research.expressions.super_alpha import (
    SuperScopeError,
    validate_super_expressions,
)
from alpha_research.domain.events import emit_execution_event
from alpha_research.workflows.native_review import construct_reviewed_native, review_native


@dataclass(frozen=True)
class ValidatedSuperProposal:
    proposal_json: str
    validation_json: str
    pack_path: Path
    proposal_sha256: str
    definition_sha256: str
    duplicate: bool

    @property
    def proposal(self):
        return json.loads(self.proposal_json)

    @property
    def validation(self):
        return json.loads(self.validation_json)


class SuperProposalService:
    def __init__(self, *, gateway, config, history, knowledge, packs, recorder, native_knowledge=None):
        self.gateway = gateway
        self.config = deepcopy(config)
        self.history = history
        self.knowledge = knowledge
        self.packs = packs
        self.recorder = recorder
        self.native_knowledge = native_knowledge

    def construct(
        self,
        *,
        run,
        run_path,
        region,
        objective,
        delay,
        research_id,
        execution_context=None,
        preparation_only=False,
        stopped=lambda: False,
    ):
        config = self.config
        run_id = run["run_id"]
        gateway = PlatformCasePort(self.gateway, CaseBinding(run_id, run_id))
        operators = gateway.call("get_operators")
        if not isinstance(operators, list):
            raise SuperScopeError("live operator catalog is unavailable")
        knowledge = self.knowledge
        prior_super_findings = self.history.super_findings(
            region, objective, exclude_run_id=run_id
        )
        context = {
            "objective": objective,
            "scope": {"region": region, "delay": delay},
            "active_submitted_pool": run["active_submitted_pool"],
            "prior_super_findings": prior_super_findings,
            "platform_super_schema": run["platform_super_schema"],
            "allowed_delays": run["allowed_delays"],
            "operator_catalog": [
                row
                for row in operators
                if isinstance(row, dict)
                and isinstance(row.get("scope"), list)
                and any(scope in row["scope"] for scope in ("SELECTION", "COMBO"))
            ],
        }
        if (self.native_knowledge is not None and not preparation_only
                and not (execution_context and execution_context.controlled)):
            hint = self.native_knowledge.capture(scope={"region": region, "delay": delay,
                "universe": (config.get("scope") or {}).get("universe")}, family="super")
            if hint["items"]:
                context["optional_cognition"] = hint
                context["optional_cognition_instruction"] = "Historical advisory observations only; do not infer qualification or override current platform constraints."
        rule_pack = knowledge.build_pack("construct_super", context)
        identity = DecisionIdentity.for_research(research_id)
        pack_path = Path(self.packs.retain(rule_pack, identity=identity)["source_ref"])
        emit_execution_event(
            execution_context,
            "super.knowledge_pack_persisted",
            research_id=research_id,
            run_id=run_id,
            knowledge_pack_ref=str(pack_path),
        )
        recorder = self.recorder
        def construct(revision):
            proposal = (
                _decision := recorder.invoke(
                    DecisionRequest.create(
                        "construct_super",
                        {**context, "knowledge_pack": rule_pack, **revision},
                        knowledge_pack_ref=str(pack_path),
                        identity=identity,
                    )
                )
            ).decision
            emit_execution_event(
                execution_context,
                "super.proposal_generated",
                research_id=research_id,
                run_id=run_id,
                model_session_id=_decision.identity.session_id,
                model_call_id=_decision.call_id,
                proposal_sha256=__import__("hashlib")
                .sha256(
                    json.dumps(proposal, ensure_ascii=False, sort_keys=True).encode("utf-8")
                )
                .hexdigest(),
                knowledge_pack_ref=str(pack_path),
                prior_super_finding_count=len(prior_super_findings),
            )
            for key in (
                "selection",
                "combo",
                "hypothesis",
                "rationale",
                "failure_criterion",
            ):
                if not isinstance(proposal.get(key), str) or not proposal[key].strip():
                    raise SuperScopeError(f"Super proposal lacks {key}")
            settings = proposal.get("settings")
            if not isinstance(settings, dict) or settings.get("region") != region:
                raise SuperScopeError("Super proposal changed the required Region")
            if delay is not None and settings.get("delay") != delay:
                raise SuperScopeError("Super proposal changed the required Delay")
            for key in (
                "universe",
                "neutralization",
                "decay",
                "truncation",
                "pasteurization",
            ):
                fixed = (config.get("scope") or {}).get(key)
                if fixed is not None and settings.get(key) != fixed:
                    raise SuperScopeError(f"Super proposal changed configured {key}")
            validation = validate_super_expressions(
                proposal["selection"], proposal["combo"], operators
            )
            proposal.pop("economic_review", None)
            return proposal, validation
        try:
            proposal, validation = construct_reviewed_native(
                construct, lambda proposal: review_native(
                    recorder, identity, workflow="super", proposal=proposal,
                    settings=proposal["settings"], evidence=context,
                    knowledge_pack=rule_pack, pack_path=pack_path),
                review_required=not preparation_only and (
                    execution_context is None or not execution_context.controlled),
                stopped=stopped)
        except ValueError as exc:
            raise SuperScopeError(str(exc)) from exc
        settings = proposal["settings"]
        proposal_sha256 = hashlib.sha256(
            json.dumps(
                proposal, ensure_ascii=False, sort_keys=True, separators=(",", ":")
            ).encode("utf-8")
        ).hexdigest()
        candidate_definition_sha256 = hashlib.sha256(
            json.dumps(
                {
                    "selection": proposal["selection"],
                    "combo": proposal["combo"],
                    "settings": settings,
                },
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest()
        return ValidatedSuperProposal(
            json.dumps(proposal, ensure_ascii=False, allow_nan=False),
            json.dumps(validation, ensure_ascii=False, allow_nan=False),
            pack_path,
            proposal_sha256,
            candidate_definition_sha256,
            any(
                row.get("candidate_definition_sha256") == candidate_definition_sha256
                for row in prior_super_findings
            ),
        )
