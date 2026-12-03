"""Single-batch Regular Alpha research planning and execution."""

from alpha_research.workflows.regular.batch_repository import BatchRepository
from alpha_research.workflows.regular.contracts import (
    platform_settings,
    production_runner_variant,
)
import hashlib
import re
import json
from alpha_research.expressions.validator import validate
from alpha_research.qualification.ppa import (
    PPA_MAX_FIELDS,
    PPA_MAX_OPERATORS,
    PPA_MIN_SHARPE,
)
from alpha_research.progress import write_progress
from alpha_research.workflows.regular.errors import ResearchError
from alpha_research.workflows.regular.field_catalog import (
    _field_summaries,
)
from alpha_research.workflows.regular.events import _emit_execution_event


class ProposalService:
    def __init__(self, *, batches, decisions, knowledge, simulation_cache):
        self.batches = batches
        self.decisions = decisions
        self.knowledge = knowledge
        self.simulation_cache = simulation_cache

    def construct(
        self,
        *,
        diagnosis_id,
        remedy_id,
        objective,
        research_type,
        scope,
        dataset_id,
        field_rows,
        core_fields,
        probe_plan,
        required_dimensions,
        operator_catalog,
        remedy_reference,
        prior_case,
        prior_research,
        probe_results,
        probe_observations,
        sources,
        batch_dir,
        execution_context,
        catalog,
        operators,
        dataset_selection,
        fields,
    ):
        identity = BatchRepository.decision_identity(batch_dir)
        construction_context = {
            "objective": objective,
            "research_type": research_type,
            "ppa_rules": (
                {
                    "max_operators": PPA_MAX_OPERATORS,
                    "max_data_fields": PPA_MAX_FIELDS,
                    "min_sharpe": PPA_MIN_SHARPE,
                }
                if research_type == "PPA"
                else None
            ),
            "scope": scope,
            "dataset_id": dataset_id,
            "fields": _field_summaries(
                [
                    field_rows[field_id]
                    for field_id in core_fields
                    if field_id in field_rows
                ]
            ),
            "probe_plan": {**probe_plan, "required_dimensions": required_dimensions},
            "core_fields": core_fields,
            "operator_catalog": operator_catalog,
            "remedy_reference": remedy_reference,
            "prior_batches": prior_case.get("batches", []),
            # Reuse the same-scope historical evidence already supplied to probe
            # planning; proposal generation must see the outcomes it is expected
            # to improve, not only field-level probe history.
            "prior_campaign_findings": prior_research or [],
            "probe_results": probe_results,
            "probe_observations": probe_observations,
            "available_evidence": {
                field_id: {
                    dimension: sorted(values)
                    for dimension, values in dimensions.items()
                }
                for field_id, dimensions in sources.items()
            },
        }
        proposal = (
            _decision := self.decisions.decide(
                "construct_batch", construction_context, identity=identity
            )
        ).decision
        _emit_execution_event(
            execution_context,
            "regular.proposal_generated",
            research_id=identity.research_id,
            dataset_id=dataset_id,
            batch_ref=str(batch_dir),
            model_session_id=_decision.identity.session_id,
            model_call_id=_decision.call_id,
            proposal_sha256=hashlib.sha256(
                json.dumps(
                    proposal, ensure_ascii=False, sort_keys=True, separators=(",", ":")
                ).encode("utf-8")
            ).hexdigest(),
            variant_count=len(proposal.get("variants", []))
            if isinstance(proposal.get("variants"), list)
            else None,
            prior_campaign_finding_count=len(prior_research or []),
        )
        proposal.pop("field_report", None)
        proposed_expressions = [
            row.get("expression")
            for row in proposal.get("variants", [])
            if isinstance(row, dict) and isinstance(row.get("expression"), str)
        ]
        used_operators = sorted(
            {
                name
                for expression in proposed_expressions
                for name in re.findall(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*\(", expression)
            }
        )
        draft_pack = self.knowledge.build_pack(
            "construct_batch",
            {
                **construction_context,
                "proposal": proposal,
                "hypothesis": proposal.get("hypothesis", ""),
                "operator_names": used_operators,
            },
        )
        exact_operator_notes = draft_pack["l2_operator_notes"]
        related_evidence = draft_pack["l3_evidence"]
        if exact_operator_notes or related_evidence:
            proposal = (
                _decision := self.decisions.decide(
                    "construct_batch",
                    {
                        **construction_context,
                        "draft_proposal": proposal,
                        "proposal": proposal,
                        "operator_names": used_operators,
                        "exact_operator_notes": exact_operator_notes,
                        "related_evidence": related_evidence,
                    },
                    identity=identity,
                )
            ).decision
            _emit_execution_event(
                execution_context,
                "regular.proposal_refined",
                research_id=identity.research_id,
                dataset_id=dataset_id,
                batch_ref=str(batch_dir),
                model_session_id=_decision.identity.session_id,
                model_call_id=_decision.call_id,
                proposal_sha256=hashlib.sha256(
                    json.dumps(
                        proposal,
                        ensure_ascii=False,
                        sort_keys=True,
                        separators=(",", ":"),
                    ).encode("utf-8")
                ).hexdigest(),
            )
            proposal.pop("field_report", None)
        if remedy_reference is not None:
            proposed_tags = proposal.get("mechanism_tags")
            if isinstance(proposed_tags, str):
                proposed_tags = [proposed_tags]
            if (
                not isinstance(proposed_tags, list)
                or any(not isinstance(item, str) for item in proposed_tags)
                or sorted(proposed_tags) != sorted(remedy_reference["mechanism_tags"])
            ):
                raise ResearchError(
                    "remedy batch must preserve the diagnosed mechanism tags"
                )
            for variant in proposal.get("variants") or []:
                reason = variant.get("reason", "") if isinstance(variant, dict) else ""
                if (
                    not isinstance(reason, str)
                    or remedy_id not in reason
                    or diagnosis_id not in reason
                ):
                    raise ResearchError(
                        "each remedy variant must cite diagnosis_id and remedy_id"
                    )
        variants = proposal.get("variants")
        if not isinstance(variants, list) or not 1 <= len(variants) <= 8:
            raise ResearchError("batch must contain one to eight variants")
        if not all(
            isinstance(proposal.get(key), str) and proposal[key].strip()
            for key in (
                "hypothesis",
                "expected_sign",
                "structure_window_rationale",
                "data_rationale",
                "operator_rationale",
                "field_relationship",
                "settings_rationale",
                "failure_criterion",
            )
        ):
            raise ResearchError(
                "canonical runner research rationales and failure criterion are required"
            )
        screened_fields = set(core_fields)
        expressions = []
        runner_variants = []
        operator_counts = {}
        validation_results = {}
        for variant in variants:
            expr = variant.get("expression") if isinstance(variant, dict) else None
            if (
                not isinstance(expr, str)
                or not isinstance(variant.get("reason"), str)
                or not variant["reason"].strip()
            ):
                raise ResearchError(
                    "each variant needs an expression and ex-ante reason"
                )
            verdict = validate(
                expr,
                dataset_id,
                catalog,
                operators,
                operator_definitions=operator_catalog,
                ppa=research_type == "PPA",
            )
            if verdict["verdict"] != "PASS":
                codes = ", ".join(error["code"] for error in verdict["errors"])
                write_progress(
                    f"第 {len(expressions) + 1} 条正式表达式校验失败 · {codes}"
                )
                raise ResearchError(f"expression rejected: {verdict['errors']}")
            validation_results[expr] = verdict
            unscreened = sorted(set(verdict["fields"]) - screened_fields)
            if unscreened:
                write_progress(
                    f"正式表达式使用了筛选结果之外的字段 · {', '.join(unscreened)}"
                )
                raise ResearchError(
                    f"expression uses fields outside the screened pool: {unscreened}"
                )
            expressions.append(expr)
            runner_variants.append(
                production_runner_variant(
                    proposal, variant, dataset_id, len(runner_variants) + 1
                )
            )
            operator_counts[expr] = verdict["operator_count"]
        if len(set(expressions)) != len(expressions):
            reason = "duplicate expressions in batch"
            self.batches.void_batch(batch_dir, reason)
            raise ResearchError(reason)
        prior_expressions = {
            expression
            for item in prior_case.get("batches", [])
            if item.get("dataset_id") == dataset_id
            for expression in item.get("expressions", [])
        }
        if prior_expressions.intersection(expressions):
            reason = "expression already tested in this case and Dataset"
            self.batches.void_batch(batch_dir, reason)
            raise ResearchError(reason)
        _emit_execution_event(
            execution_context,
            "regular.expressions_validated",
            research_id=identity.research_id,
            dataset_id=dataset_id,
            batch_ref=str(batch_dir),
            expression_count=len(expressions),
            expression_sha256=[
                hashlib.sha256(value.encode("utf-8")).hexdigest()
                for value in expressions
            ],
            field_ids=sorted(screened_fields),
            operator_counts=[
                {
                    "expression_sha256": hashlib.sha256(
                        expression.encode("utf-8")
                    ).hexdigest(),
                    "operator_count": count,
                }
                for expression, count in operator_counts.items()
            ],
        )
        simulation_settings = platform_settings(scope)
        self.simulation_cache.ensure_uncached(
            expressions,
            dataset_id,
            scope,
            simulation_settings,
            batch_dir,
            label="production simulation",
        )

        mechanism_tags = proposal.get("mechanism_tags")
        if isinstance(mechanism_tags, str):
            mechanism_tags = [mechanism_tags]
        if not isinstance(mechanism_tags, list) or not any(
            isinstance(item, str) and item.strip() for item in mechanism_tags
        ):
            mechanism_tags = [re.sub(r"\s+", " ", proposal["hypothesis"]).strip()[:100]]
        generation_tags = proposal.get("field_generation_tags")
        if isinstance(generation_tags, str):
            generation_tags = [generation_tags]
        if not isinstance(generation_tags, list) or not any(
            isinstance(item, str) and item.strip() for item in generation_tags
        ):
            generation_tags = sorted(
                {
                    f"{field_id}:{catalog[field_id]['type']}"
                    for expr in expressions
                    for field_id in validation_results[expr]["fields"]
                }
            )
        proposal["mechanism_tags"] = [
            item.strip()
            for item in mechanism_tags
            if isinstance(item, str) and item.strip()
        ]
        proposal["field_generation_tags"] = [
            item.strip()
            for item in generation_tags
            if isinstance(item, str) and item.strip()
        ]

        prereg = {
            "objective": objective,
            "research_type": research_type,
            "dataset_id": dataset_id,
            "dataset_selection": dataset_selection,
            "scope": scope,
            "fields": fields,
            "probe_plan": probe_plan,
            "required_field_dimensions": required_dimensions,
            "proposal": proposal,
            "variants": variants,
            "simulation_settings": simulation_settings,
            "operator_counts": operator_counts,
            "validation": validation_results,
            "remedy_reference": (
                {
                    key: value
                    for key, value in remedy_reference.items()
                    if key != "remedy"
                }
                | {"remedy": remedy_reference["remedy"]}
                if remedy_reference
                else None
            ),
        }
        return prereg, runner_variants
