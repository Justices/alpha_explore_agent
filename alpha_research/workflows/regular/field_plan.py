"""Field-by-field Regular Alpha plan and bounded execution.

This collaborator owns only construction/repair and child batch sequencing.
It delegates all gateway writes and recovery to the existing ResearchAgent
Simulation Intent controls, and never invokes a model directly.
"""

from alpha_research.workflows.regular.batch_repository import BatchRepository
from alpha_research.workflows.regular.contracts import platform_settings, use_fixed_field_packets
import hashlib
import time
from alpha_research.progress import write_pipeline_progress

from alpha_research.workflows.regular.errors import ResearchError, BatchRecoveryRequired
from alpha_research.workflows.regular.field_catalog import _field_summaries, _catalog, optional_field_metadata
from alpha_research.workflows.regular.semantic_evidence import select_semantic_evidence
from alpha_research.workflows.regular.relationship_graph import select_graph_evidence
from alpha_research.workflows.regular.mechanism_memory import prepare_history
from alpha_research.knowledge.research_hint_projection import project_research_hints
from alpha_research.workflows.regular.field_pipeline.common import (
    ANCHOR_PACKING, field_generation_progress, generation_ranges,
)


from alpha_research.domain.events import emit_execution_event
from alpha_research.domain.signal_variants import STANDALONE_POLICY
from alpha_research.simulation.budget import SimulationBudgetExceeded
from alpha_research.state.store import atomic_write_json
from alpha_research.workflows.regular.structure_research import prepare_plan, inspect_structure_plan
from alpha_research.workflows.regular.signal_research import construct_signal_packet, skipped_field
from alpha_research.workflows.regular.field_diagnostics import project_field_diagnostics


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
        if context.field_research_version != 3:
            raise BatchRecoveryRequired("legacy field research cannot continue; original evidence retained")
        if _pipeline is None and context.memory_account_namespace is not None:
            from alpha_research.workflows.regular.mechanism_sharing import capture_memory_namespace
            if capture_memory_namespace(batch_dir, self.pipelines.gateway) != context.memory_account_namespace:
                raise BatchRecoveryRequired("research memory account identity changed")
        pipeline = _pipeline or self.pipelines.create(
            batch_dir, context, execution_context=execution_context
        )
        budget_exhausted = False
        try:
            # A resumed pipeline may already own readers. Initialization also
            # belongs inside the drain guard, including evidence/identity reads.
            identity = BatchRepository(batch_dir).decision_identity()
            dataset_id = context.dataset_id
            workflow = "ppa" if context.research_type == "PPA" else "regular"
            description = context.dataset_selection.get("description")
            settings = platform_settings(context.scope)
            seen = {
                expression
                for batch in prior_case.get("batches", [])
                if batch.get("dataset_id") == dataset_id
                for expression in batch.get("expressions", [])
            }
            vector_adapters = sorted(name for name in operators if name.startswith("vec_"))
            saved = _saved_plan or {}
            if _saved_plan is not None:
                pipeline.producer.group_policy = saved.get("group_policy")
                pipeline.producer.replay_unpublished = True
            variants = list(saved.get("variants", []))
            validation = dict(saved.get("validation", {}))
            failures = list(saved.get("field_failures", []))
            seen.update(item["expression"] for item in variants)
            pipeline.producer.groups = list(saved.get("groups", []))
            pipeline.producer.field_skips = list(saved.get("field_skips", []))
            generation = field_generation_progress(
                saved.get("generation_progress"), len(core_fields),
                fixed=not saved and use_fixed_field_packets(self.decisions, "construct_field_expressions"),
            )
            if not saved:
                generation.setdefault("packing", ANCHOR_PACKING)
                generation["standalone_policy"] = STANDALONE_POLICY
            pipeline.producer.generation_progress = generation
            if not saved:
                # Save the pool and cursor before the first model call. Resume
                # can finish generation using the captured input evidence.
                pipeline.producer.publish(target_fields=core_fields, variants=variants,
                                          validation=validation, failures=failures)
            preparation_started = time.monotonic()
            structure_plan, pipeline.producer.structure_plan = prepare_plan(
                context, self.decisions, identity, saved.get("structure_plan"),
                standalone_policy=generation.get("standalone_policy"),
                stopped=lambda: bool(self.stop_flag and self.stop_flag.exists()),
                prepare_history_fn=prepare_history)
            write_pipeline_progress("字段语义与假设计划已就绪", phase="structure_ready", workflow=workflow,
                                    metrics={"elapsed_ms": round((time.monotonic() - preparation_started) * 1000, 3),
                                             "fields": len(core_fields),
                                             "selected_anchors": len(structure_plan["relationships"]),
                                             "unselected_anchors": len(core_fields) - len(structure_plan["relationships"])})
            pipeline.producer.publish(target_fields=core_fields, variants=variants,
                                      validation=validation, failures=failures)
            # Model packets and platform groups have different purposes. Build
            # inventory ahead of the readers; only the dispatcher groups by 8.
            selected = {row["anchor_field"]: row for row in structure_plan["relationships"]}
            for start, end in generation_ranges(core_fields, selected, generation):
                if end <= generation["next_field_offset"]:
                    continue
                targets = core_fields[start:end]
                skipped = [field for field in targets if field not in selected]
                active = [field for field in targets if field in selected]
                if active:
                    if pipeline.dispatcher.deferred:
                        pipeline.dispatcher.wait_for_refill()
                        # A single research/model owner commits qualification
                        # between packets while the dispatcher keeps collecting.
                        # Never interleave calls during an unfinished replay.
                        if (pipeline.producer.group_policy is not None
                                and generation.get("feedback_snapshot") is None):
                            pipeline.recovery.qualify_ready_prefix(pipeline.producer.groups)
                    if (pipeline.dispatcher.remaining_budget() == 0
                            and generation.get("feedback_snapshot") is None):
                        raise SimulationBudgetExceeded("no expression budget remains")
                    if self.stop_flag and self.stop_flag.exists():
                        raise ResearchError("stopped before signal generation")
                    # Freeze observations before the call. Resume of an unfinished
                    # packet must not silently change the model decision context.
                    snapshot = generation.get("feedback_snapshot")
                    if snapshot is None:
                        snapshot = {"field_offset": start,
                                    "observations": pipeline.dispatcher.feedback_snapshot()}
                        if pipeline.producer.group_policy is not None:
                            snapshot["mechanism_observations"] = pipeline.recovery.mechanism_feedback(
                                pipeline.producer.groups, structure_plan, settings, variants)
                        generation["feedback_snapshot"] = snapshot
                        write_pipeline_progress("后续生成反馈版本已冻结", phase="feedback_frozen",
                                                workflow=workflow,
                                                metrics={"feedback_rows": len(snapshot["observations"]),
                                                         "mechanism_observations": len(snapshot.get("mechanism_observations", []))})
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
                        **project_field_diagnostics(context, relevant),
                        "vector_field_ids": [field for field in core_fields
                                             if field in relevant and catalog[field]["type"] == "VECTOR"],
                        "vector_adapters": vector_adapters, "operator_catalog": operator_catalog,
                        "prior_expressions": sorted(seen), "research_type": context.research_type,
                        "prior_campaign_findings": context.prior_research,
                        "observed_simulation_feedback": snapshot["observations"],
                    }
                    if getattr(context, "optional_cognition", None) is not None:
                        advisory = project_research_hints(context.optional_cognition, relevant)
                        if advisory["items"]:
                            request["optional_cognition"] = advisory
                            request["optional_cognition_instruction"] = "Advisory only; do not modify the frozen hypothesis or admissible fields."
                    if snapshot.get("mechanism_observations"):
                        request["observed_mechanism_feedback"] = snapshot["mechanism_observations"]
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
                    packet_started = time.monotonic()
                    accepted, rejected = construct_signal_packet(
                        self.decisions, identity, request, structure_plan, context, catalog,
                        operators, seen, execution_context=execution_context,
                        stopped=lambda: bool(self.stop_flag and self.stop_flag.exists()),
                    )
                    write_pipeline_progress(f"{dataset_id} · 表达式审核完成 · 通过 {len(accepted)} 条", phase="packet_reviewed", workflow=workflow,
                                            metrics={"elapsed_ms": round((time.monotonic() - packet_started) * 1000, 3),
                                                     "fields": len(active), "accepted": len(accepted),
                                                     "rejected": len(rejected),
                                                     "admitted_families": len({item["field_id"] for item, _ in accepted}),
                                                     "admitted_expressions": len(accepted),
                                                     "rejected_families": len(rejected)})
                    for item, verdict in accepted:
                        variants.append(item)
                        validation[item["expression"]] = verdict
                        seen.add(item["expression"])
                    failures.extend(rejected)
                pipeline.producer.field_skips.extend(skipped_field(field) for field in skipped)
                generation.pop("feedback_snapshot", None)
                generation["next_field_offset"] = end
                pipeline.producer.publish(target_fields=core_fields, variants=variants,
                                          validation=validation, failures=failures)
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
                if (pipeline.dispatcher.deferred and pipeline.producer.group_policy is not None
                        and not budget_exhausted):
                    pipeline.dispatcher.drain(
                        on_progress=lambda: pipeline.recovery.qualify_ready_prefix(pipeline.producer.groups)
                    )
                else:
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
        if context.field_research_version != 3:
            raise BatchRecoveryRequired("legacy field research cannot continue; original evidence retained")
        if _pipeline is None and context.memory_account_namespace is not None:
            from alpha_research.workflows.regular.mechanism_sharing import capture_memory_namespace
            if capture_memory_namespace(batch_dir, self.pipelines.gateway) != context.memory_account_namespace:
                raise BatchRecoveryRequired("research memory account identity changed")
        pipeline = _pipeline or self.pipelines.create(
            batch_dir, context, execution_context=execution_context
        )
        repository = pipeline.producer.repository
        plan = repository.load_plan()
        inspect_structure_plan(context, plan, current_only=True)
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
            evidence = (plan.get("variants", []) + plan.get("field_failures", [])
                        + plan.get("field_skips", []))
            if (not all(isinstance(row, dict) and isinstance(row.get("field_id"), str)
                        for row in evidence)
                    or {row["field_id"] for row in evidence} != set(targets[:cursor])):
                raise BatchRecoveryRequired("saved field generation cursor has incomplete field evidence")
            # Resolve all arguments before acquiring dispatch ownership.
            catalog = _catalog(context.fields, context.dataset_id,
                               allow_missing_metadata=optional_field_metadata(context))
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
