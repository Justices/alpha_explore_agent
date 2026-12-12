"""Field-by-field Regular Alpha plan and bounded execution.

This collaborator owns only construction/repair and child batch sequencing.
It delegates all gateway writes and recovery to the existing ResearchAgent
Simulation Intent controls, and never invokes a model directly.
"""

from alpha_research.workflows.regular.batch_repository import BatchRepository
from alpha_research.workflows.regular.contracts import (
    has_complete_runner_research,
    platform_settings,
)
import hashlib
import json

from alpha_research.expressions.validator import validate
from alpha_research.progress import write_progress
from alpha_research.workflows.regular.errors import ResearchError, BatchRecoveryRequired
from alpha_research.integrations.model.errors import ModelError
from alpha_research.agents.governance import ModelBudgetError
from alpha_research.workflows.regular.field_catalog import _field_summaries, _catalog
from alpha_research.workflows.regular.semantic_evidence import select_semantic_evidence
from alpha_research.workflows.regular.relationship_graph import select_graph_evidence
from alpha_research.workflows.regular.mechanism_memory import prepare_history
from alpha_research.workflows.regular.field_pipeline.common import field_generation_progress


from alpha_research.domain.events import emit_execution_event
from alpha_research.simulation.budget import SimulationBudgetExceeded
from alpha_research.state.store import atomic_write_json
from alpha_research.workflows.regular.structure_research import prepare_plan, prepare_variants, inspect_structure_plan
from alpha_research.workflows.regular.signal_research import construct_signal_packet, skipped_field


class FieldPlanService:
    def __init__(self, *, stop_flag, decisions, pipelines):
        self.stop_flag = stop_flag
        self.decisions = decisions
        self.pipelines = pipelines

    def construct(
        self,
        batch_dir,
        context,
        core_fields,
        field_rows,
        catalog,
        operators,
        operator_catalog,
        prior_case,
        *,
        execution_context=None,
        _pipeline=None,
        _saved_plan=None,
    ):
        pipeline = _pipeline or self.pipelines.create(
            batch_dir, context, execution_context=execution_context
        )
        budget_exhausted = False
        try:
            # A resumed pipeline may already own readers. Initialization also
            # belongs inside the drain guard, including evidence/identity reads.
            identity = BatchRepository(batch_dir).decision_identity()
            dataset_id = context.dataset_id
            description = context.dataset_selection.get("description")
            settings = platform_settings(context.scope)
            seen = {
                expression
                for batch in prior_case.get("batches", [])
                if batch.get("dataset_id") == dataset_id
                for expression in batch.get("expressions", [])
            }
            screened = set(core_fields)
            vector_adapters = sorted(name for name in operators if name.startswith("vec_"))
            saved = _saved_plan or {}
            variants = list(saved.get("variants", []))
            validation = dict(saved.get("validation", {}))
            failures = list(saved.get("field_failures", []))
            seen.update(item["expression"] for item in variants)
            pipeline.producer.groups = list(saved.get("groups", []))
            signal_mode = context.field_research_version == 3
            if signal_mode:
                pipeline.producer.field_skips = list(saved.get("field_skips", []))
            generation = field_generation_progress(
                saved.get("generation_progress"), len(core_fields)
            )
            packet_size = generation["packet_size"]
            pipeline.producer.generation_progress = generation
            if not saved:
                # Save the pool and cursor before the first model call. Resume
                # can finish generation using the captured input evidence.
                pipeline.producer.publish(target_fields=core_fields, variants=variants,
                                          validation=validation, failures=failures)
            structure_plan = None
            if context.field_research_version in {2, 3}:
                structure_plan, pipeline.producer.structure_plan = prepare_plan(
                    context, self.decisions, identity, saved.get("structure_plan"),
                    stopped=lambda: bool(self.stop_flag and self.stop_flag.exists()))
                pipeline.producer.publish(target_fields=core_fields, variants=variants,
                                          validation=validation, failures=failures)
            # Model packets and platform groups have different purposes. Build
            # inventory ahead of the readers; only the dispatcher groups by 8.
            for start in range(generation["next_field_offset"], len(core_fields), packet_size):
                targets = core_fields[start : start + packet_size]
                if signal_mode:
                    selected = {row["anchor_field"]: row for row in structure_plan["relationships"]}
                    skipped = [field for field in targets if field not in selected]
                    active = [field for field in targets if field in selected]
                    if active:
                        if pipeline.dispatcher.deferred:
                            pipeline.dispatcher.wait_for_refill()
                        if self.stop_flag and self.stop_flag.exists():
                            raise ResearchError("stopped before signal generation")
                        # Freeze observations before the call. Resume of an unfinished
                        # packet must not silently change the model decision context.
                        snapshot = generation.get("feedback_snapshot")
                        if snapshot is None:
                            snapshot = {"field_offset": start,
                                        "observations": pipeline.dispatcher.feedback_snapshot()}
                            generation["feedback_snapshot"] = snapshot
                            pipeline.producer.publish(target_fields=core_fields, variants=variants,
                                                      validation=validation, failures=failures)
                        families = [selected[field] for field in active]
                        relevant = {field for row in families for field in row["field_ids"]}
                        request = {
                            "objective": context.objective, "scope": context.scope,
                            "simulation_settings": settings, "dataset_id": dataset_id,
                            "dataset_description": description, "target_field_ids": active,
                            "signal_research_version": 3, "signal_hypotheses": families,
                            "fields": _field_summaries([field_rows[field] for field in core_fields if field in relevant]),
                            "vector_field_ids": [field for field in core_fields
                                                 if field in relevant and catalog[field]["type"] == "VECTOR"],
                            "vector_adapters": vector_adapters, "operator_catalog": operator_catalog,
                            "prior_expressions": sorted(seen), "research_type": context.research_type,
                            "prior_campaign_findings": context.prior_research,
                            "observed_simulation_feedback": snapshot["observations"],
                        }
                        semantic_evidence = select_semantic_evidence(structure_plan, relevant)
                        if semantic_evidence is not None:
                            request["semantic_evidence"] = semantic_evidence
                            request["semantic_requirements"] = (
                                "Use the frozen source excerpts, semantic interpretations and field_usage. "
                                "Do not invent field semantics, units or timing. Separate the mathematical "
                                "signal transformation from its unverified economic hypothesis."
                            )
                        if structure_plan.get("mechanism_memory_contract"):
                            history, _ = prepare_history(context)
                            request["mechanism_history"] = history
                        graph_evidence = select_graph_evidence(structure_plan, families, relevant)
                        if graph_evidence is not None:
                            request["relationship_graph_evidence"] = graph_evidence
                        accepted, rejected = construct_signal_packet(
                            self.decisions, identity, request, structure_plan, context, catalog,
                            operators, seen, execution_context=execution_context,
                            stopped=lambda: bool(self.stop_flag and self.stop_flag.exists()),
                        )
                        for item, verdict in accepted:
                            variants.append(item)
                            validation[item["expression"]] = verdict
                            seen.add(item["expression"])
                        failures.extend(rejected)
                    pipeline.producer.field_skips.extend(skipped_field(field) for field in skipped)
                    generation.pop("feedback_snapshot", None)
                    generation["next_field_offset"] = min(start + packet_size, len(core_fields))
                    pipeline.producer.publish(target_fields=core_fields, variants=variants,
                                              validation=validation, failures=failures)
                    continue
                if pipeline.dispatcher.deferred:
                    pipeline.dispatcher.wait_for_refill()
                feedback = {}
                baseline_fallbacks = {}
                for attempt in range(2):
                    if self.stop_flag and self.stop_flag.exists():
                        raise ResearchError(
                            "stopped before the field plan was completed"
                        )
                    request = {
                        "objective": context.objective,
                        "scope": context.scope,
                        "simulation_settings": settings,
                        "dataset_id": dataset_id,
                        "dataset_description": description,
                        "target_field_ids": targets,
                        "fields": _field_summaries(
                            [field_rows[field_id] for field_id in (core_fields if structure_plan else targets)]
                        ),
                        "vector_field_ids": [
                            field_id
                            for field_id in targets
                            if catalog[field_id]["type"] == "VECTOR"
                        ],
                        "vector_adapters": vector_adapters,
                        "operator_catalog": operator_catalog,
                        "prior_expressions": sorted(seen),
                    }
                    if structure_plan is not None:
                        request["dataset_structure_plan"] = structure_plan
                        request["research_type"] = context.research_type
                    if feedback:
                        request["validation_feedback"] = [
                            error for errors in feedback.values() for error in errors
                        ]
                    if context.prior_research:
                        request["prior_campaign_findings"] = context.prior_research
                    try:
                        response = (
                            _decision := self.decisions.decide(
                                "construct_field_expressions",
                                request,
                                identity=identity,
                            )
                        ).decision
                        emit_execution_event(
                            execution_context,
                            "regular.field_expression_proposal_generated",
                            research_id=identity.research_id,
                            dataset_id=dataset_id,
                            batch_ref=str(batch_dir),
                            target_field_ids=targets,
                            attempt=attempt + 1,
                            model_session_id=_decision.identity.session_id,
                            model_call_id=_decision.call_id,
                            proposal_sha256=hashlib.sha256(
                                json.dumps(
                                    response,
                                    ensure_ascii=False,
                                    sort_keys=True,
                                    separators=(",", ":"),
                                ).encode("utf-8")
                            ).hexdigest(),
                        )
                        rows = (
                            response.get("fields")
                            if isinstance(response, dict)
                            else None
                        )
                        if not isinstance(rows, list):
                            raise ResearchError(
                                "field construction must return a fields list"
                            )
                    except (ModelError, ModelBudgetError):
                        raise
                    except Exception as exc:
                        for field_id in targets:
                            originals = feedback.get(field_id) or [
                                {"field_id": field_id}
                            ]
                            failures.extend(
                                {**row, "repair_error": str(exc)}
                                if attempt
                                else {**row, "reason": str(exc)}
                                for row in originals
                            )
                        break
                    rejected = {}
                    for field_id in targets:
                        proposals = [
                            row
                            for row in rows
                            if isinstance(row, dict) and row.get("field_id") == field_id
                        ]
                        if len(proposals) != 1:
                            failures.extend(
                                feedback.get(field_id)
                                or [
                                    {
                                        "field_id": field_id,
                                        "reason": "missing or repeated field proposal",
                                    }
                                ]
                            )
                            continue
                        proposed = proposals[0].get("variants")
                        originals = feedback.get(field_id, [])
                        planned_anchor = structure_plan is not None and any(
                            row["anchor_field"] == field_id for row in structure_plan["relationships"])
                        limit = 3 if planned_anchor else len(originals) if attempt else 3
                        if planned_anchor and isinstance(proposed, list) and proposed:
                            try:
                                baseline_fallbacks[field_id] = prepare_variants(
                                    proposed[:1], field_id, structure_plan, context, catalog,
                                    operators, seen, baseline_only=True)[0]
                            except ResearchError:
                                pass
                        if (
                            not isinstance(proposed, list)
                            or not 1 <= len(proposed) <= limit
                        ):
                            reason = (
                                proposals[0].get("unresolved_reason")
                                or f"expected one to {limit} variants"
                            )
                            if (
                                not attempt
                                and proposed == []
                                and (
                                    catalog[field_id]["type"] != "VECTOR"
                                    or vector_adapters
                                )
                            ):
                                rejected[field_id] = [
                                    {
                                        "field_id": field_id,
                                        "expression": None,
                                        "reason": reason,
                                    }
                                ]
                            else:
                                failures.extend(
                                    [
                                        {**row, "repair_error": reason}
                                        for row in originals
                                    ]
                                    or [{"field_id": field_id, "reason": reason}]
                                )
                            continue
                        if structure_plan is not None and planned_anchor:
                            try:
                                proposed = prepare_variants(proposed, field_id, structure_plan,
                                                            context, catalog, operators, seen)
                            except ResearchError as exc:
                                rejected[field_id] = [
                                    {"field_id": field_id, "expression": item.get("expression") if isinstance(item, dict) else None,
                                     "reason": str(exc), "variant_reason": item.get("reason") if isinstance(item, dict) else None}
                                    for item in proposed]
                                continue
                        for variant in proposed:
                            if not isinstance(variant, dict):
                                variant = {}
                            expression = variant.get("expression")
                            reason = variant.get("reason")
                            research = variant.get("research")
                            failure = None
                            if (
                                not isinstance(expression, str)
                                or not expression.strip()
                                or not isinstance(reason, str)
                                or not reason.strip()
                                or not has_complete_runner_research(research)
                            ):
                                failure = "missing expression or per-variant research"
                            elif expression in seen:
                                failure = "duplicate or previously tested expression"
                            else:
                                if structure_plan is not None and not planned_anchor:
                                    research = dict(research)
                                    research.pop("relationship_evidence", None)
                                    variant = {**variant, "research": research}
                                verdict = validate(
                                    expression,
                                    dataset_id,
                                    catalog,
                                    operators,
                                    operator_definitions=operator_catalog,
                                    ppa=context.research_type == "PPA",
                                    relationship_evidence=research.get("relationship_evidence"),
                                )
                                if verdict["verdict"] != "PASS":
                                    failure = verdict["errors"]
                                elif (
                                    field_id not in verdict["fields"]
                                    or set(verdict["fields"]) - screened
                                ):
                                    failure = "expression must reference its target and only screened fields"
                                elif structure_plan is not None and not planned_anchor:
                                    try:
                                        variant = prepare_variants([variant], field_id, structure_plan,
                                            context, catalog, operators, seen)[0]
                                        research = variant["research"]
                                    except ResearchError as exc:
                                        failure = str(exc)
                            if failure:
                                rejection = {
                                    "field_id": field_id,
                                    "expression": expression,
                                    "reason": failure,
                                }
                                if not attempt:
                                    rejection.update(
                                        variant_reason=reason, research=research
                                    )
                                rejected.setdefault(field_id, []).append(rejection)
                                continue
                            seen.add(expression)
                            validation[expression] = verdict
                            variants.append(
                                {
                                    "field_id": field_id,
                                    "expression": expression,
                                    "reason": reason,
                                    "research": research,
                                    **({"comparison": variant["comparison"]} if "comparison" in variant else {}),
                                }
                            )
                        failures.extend(originals[len(proposed) :])
                    if attempt:
                        failures.extend(
                            error for errors in rejected.values() for error in errors
                        )
                    elif rejected:
                        feedback = rejected
                        targets = list(feedback)
                        write_progress(
                            f"{dataset_id} · 正在反馈未生成或未通过校验的表达式"
                        )
                    else:
                        break
                accepted_fields = {row["field_id"] for row in variants}
                for field_id, baseline in baseline_fallbacks.items():
                    if field_id in accepted_fields or baseline["expression"] in seen:
                        continue
                    expression = baseline["expression"]
                    verdict = validate(expression, dataset_id, catalog, operators,
                                       operator_definitions=operator_catalog,
                                       ppa=context.research_type == "PPA")
                    if verdict["verdict"] == "PASS":
                        variants.append({"field_id": field_id, **{key: baseline[key] for key in
                            ("expression", "reason", "research", "comparison")}})
                        validation[expression] = verdict
                        seen.add(expression)
                generation["next_field_offset"] = min(start + packet_size, len(core_fields))
                pipeline.producer.publish(
                    target_fields=core_fields,
                    variants=variants,
                    validation=validation,
                    failures=failures,
                )
            pipeline.producer.publish(
                target_fields=core_fields,
                variants=variants,
                validation=validation,
                failures=failures,
                final=True,
            )
        except SimulationBudgetExceeded:
            budget_exhausted = True
        except BatchRecoveryRequired as exc:
            if not pipeline.dispatcher.is_isolated(exc):
                raise
        finally:
            # Hold execution ownership until submitted work is drained. A
            # failed model round cannot start another queued group here.
            try:
                pipeline.dispatcher.drain()
            except SimulationBudgetExceeded:
                budget_exhausted = True
            except BatchRecoveryRequired as exc:
                if not pipeline.dispatcher.is_isolated(exc):
                    raise
        emit_execution_event(
            execution_context,
            "regular.field_plan_persisted",
            research_id=identity.research_id,
            dataset_id=dataset_id,
            batch_ref=str(batch_dir),
            target_field_count=len(core_fields),
            variant_count=len(variants),
            failure_count=len(failures),
            field_plan_ref=str(batch_dir / "field_research_plan.json"),
            field_plan_sha256=hashlib.sha256(
                (batch_dir / "field_research_plan.json").read_bytes()
            ).hexdigest(),
        )
        result = self.execute(
            batch_dir,
            context,
            execution_context=execution_context,
            resume_published=not budget_exhausted and not pipeline.dispatcher.deferred,
            _pipeline=pipeline,
        )
        if budget_exhausted:
            result.update(budget_exhausted=True, field_research_status="partial")
            atomic_write_json(batch_dir / "results.json", result)
        return result

    def execute(
        self, batch_dir, context, *, execution_context=None, resume_published=False,
        _pipeline=None,
    ):
        pipeline = _pipeline or self.pipelines.create(
            batch_dir, context, execution_context=execution_context
        )
        repository = pipeline.producer.repository
        plan = repository.load_plan()
        inspect_structure_plan(context, plan)
        if (_pipeline is None and resume_published
                and plan.get("generation_complete") is False
                and "generation_progress" in plan):
            targets = plan.get("target_field_ids")
            progress = plan["generation_progress"]
            rows = {row["id"]: row for row in context.fields}
            if (not isinstance(targets, list) or not targets
                    or targets != list(rows)
                    or not isinstance(progress, dict)):
                raise BatchRecoveryRequired("saved field generation cursor is invalid")
            cursor = field_generation_progress(progress, len(targets))["next_field_offset"]
            evidence = plan.get("variants", []) + plan.get("field_failures", [])
            if context.field_research_version == 3:
                evidence += plan.get("field_skips", [])
            if (not all(isinstance(row, dict) and isinstance(row.get("field_id"), str)
                        for row in evidence)
                    or {row["field_id"] for row in evidence} != set(targets[:cursor])):
                raise BatchRecoveryRequired("saved field generation cursor has incomplete field evidence")
            # Resolve all arguments before acquiring dispatch ownership.
            catalog = _catalog(context.fields, context.dataset_id)
            operators, operator_catalog = set(context.operators), context.operator_catalog
            prior_case = self.pipelines.case_evidence.read_case(context.objective, context.scope)
            try:
                pipeline.recovery.resume_production(plan)
            except BaseException:
                pipeline.dispatcher.drain()
                raise
            return self.construct(
                batch_dir, context, targets, rows, catalog, operators, operator_catalog, prior_case,
                execution_context=execution_context, _pipeline=pipeline, _saved_plan=plan,
            )
        BatchRepository(batch_dir).record_field_plan()
        emit_execution_event(
            execution_context,
            "regular.field_plan_execution_started",
            research_id=context.research_id,
            dataset_id=context.dataset_id,
            batch_ref=str(batch_dir),
            field_plan_ref=str(repository.plan_path),
            planned_variant_count=len(plan.get("variants", [])),
        )
        result = pipeline.recovery.recover_and_qualify(
            plan, resume_published=resume_published
        )
        emit_execution_event(
            execution_context,
            "regular.field_plan_execution_completed",
            research_id=context.research_id,
            dataset_id=context.dataset_id,
            batch_ref=str(batch_dir),
            field_plan_ref=str(repository.plan_path),
            results_ref=str(batch_dir / "results.json"),
            status=result["field_research_status"],
            child_batch_count=len(result["child_batches"]),
            failure_count=len(result["execution_failures"]),
            alpha_ids=result["alpha_ids"],
            child_batch_refs=[row["batch_dir"] for row in result["child_batches"]],
        )
        return result
