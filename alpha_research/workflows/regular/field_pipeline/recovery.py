"""Simulation consumer, polling and child qualification responsibilities for the streaming Regular field pipeline."""

from alpha_research.workflows.regular.batch_repository import BatchRepository
from alpha_research.workflows.regular.contracts import platform_settings
from alpha_research.state.store import atomic_write_json, read_json
from alpha_research.workflows.regular.errors import BatchRecoveryRequired, QualificationReadPending
from alpha_research.workflows.regular.qualification_io import QualificationPrefetch
from alpha_research.progress import write_progress
from alpha_research.simulation.budget import SimulationBudgetExceeded
from alpha_research.workflows.regular.structure_comparison import collect_structure_comparisons
from alpha_research.workflows.regular.structure_research import inspect_structure_plan
from alpha_research.workflows.regular.mechanism_memory import incremental_feedback, record_memory
from alpha_research.knowledge.mechanisms import MEMORY_CONTRACT
from alpha_research.workflows.regular.field_pipeline.common import FAMILY_GROUP_POLICY
from alpha_research.workflows.regular.field_pipeline.funnel import project_research_funnel


class FieldGroupRecovery:
    def __init__(self, *, repository, dispatcher, recovery, case_evidence, batches):
        self.batches = batches
        self.repository = repository
        self.dispatcher = dispatcher
        self.recovery = recovery
        self.case_evidence = case_evidence
        self._incrementally_qualified = {}
        # Only the research owner accesses this barrier. New explicit recovery
        # constructs a fresh pipeline; never retry the failed GET in this run.
        self._qualification_block = None

    def _qualify_child(self, entry, child, *, attribute=False):
        child_context = BatchRepository(child).load_context()
        if child_context != self.repository.child_context(entry):
            raise BatchRecoveryRequired("child group lineage changed")
        io = getattr(self.dispatcher, "qualification_io", None)
        prefetched = io.take(child) if isinstance(io, QualificationPrefetch) else None
        result = self.recovery.recover(
            child, execution_context=self.dispatcher.execution_context,
            **({"prefetched_yearly": prefetched} if prefetched is not None else {}),
        )
        if attribute and result.get("attribution_status") in {"pending", "unresolved"}:
            # Campaign review already reuses a complete saved attribution.
            # Keep the original receipt and use its existing attribution owner.
            result = self.recovery.attribution.attribute_saved_batch(child, result)
        self.dispatcher.remember_qualification(child, result)
        return {
            "batch_dir": str(child),
            "alpha_ids": result["alpha_ids"],
            "candidate_status": result["candidate_status"],
            "attribution_status": result.get("attribution_status", "complete"),
        }

    def _defer_qualification(self, entry, exc):
        if self._qualification_block is None:
            self._qualification_block = (entry["group"], exc)
            write_progress("资格证据查询待恢复 · 保留已读回回测，暂停后续资格提交；健康回测继续")

    def qualify_ready_prefix(self, entries):
        """Run on the research thread only, preserving case commit order.

        A slow earlier group must not change pairwise evaluation order.
        The platform consumer remains independent of the model caller.
        """
        if (not self.dispatcher.deferred or self.dispatcher.stopped()
                or self._qualification_block is not None):
            return
        ready = self.dispatcher.ready_readbacks()
        skipped = self.dispatcher.budget_skipped()
        for entry in entries:
            number = entry["group"]
            if number in self._incrementally_qualified:
                continue
            child = self.repository.child(number)
            if child in skipped:
                continue
            if child not in ready:
                break
            io = getattr(self.dispatcher, "qualification_io", None)
            if isinstance(io, QualificationPrefetch) and not io.ready(child):
                # A later model packet may proceed while the optional reader
                # works; retain strict group order for the Case owner.
                break
            try:
                self._incrementally_qualified[number] = self._qualify_child(entry, child, attribute=True)
            except QualificationReadPending as exc:
                self._defer_qualification(entry, exc)
                break

    def mechanism_feedback(self, entries, structure, settings, variants):
        return incremental_feedback(
            self.repository.context, {"groups": entries, "simulation_settings": settings,
                                      "variants": variants},
            structure, list(self._incrementally_qualified.values()),
        )

    def inspect_plan(self, plan, *, resume_published=False):
        """Validate the whole saved queue before any reader or POST starts."""
        inspect_structure_plan(self.repository.context, plan)
        groups = plan.get("groups")
        variants, validation = plan.get("variants"), plan.get("validation")
        if (
            not isinstance(groups, list)
            or not isinstance(variants, list)
            or not isinstance(validation, dict)
            or plan.get("dataset_id") != self.repository.context.dataset_id
            or plan.get("simulation_settings")
            != platform_settings(self.repository.context.scope)
            or type(plan.get("generation_complete")) is not bool
        ):
            raise BatchRecoveryRequired(
                "streaming field plan identity or group index invalid"
            )
        group_policy = plan.get("group_policy")
        if group_policy not in (None, FAMILY_GROUP_POLICY):
            raise BatchRecoveryRequired("unknown field group policy")
        failures = []
        planned, queued, prepared, submitted = [], [], [], []
        for index, entry in enumerate(groups, start=1):
            if not isinstance(entry, dict) or entry.get("group") != index:
                raise BatchRecoveryRequired("field groups are not contiguous")
            _, group = self.repository.load_group(entry)
            if group.get("group_policy") != group_policy:
                raise BatchRecoveryRequired("field group policy differs from its saved plan")
            for variant in group["variants"]:
                expression = (
                    variant.get("expression") if isinstance(variant, dict) else None
                )
                if (
                    not isinstance(expression, str)
                    or expression not in validation
                    or not isinstance(group.get("validation"), dict)
                    or group["validation"].get(expression) != validation[expression]
                ):
                    raise BatchRecoveryRequired(
                        "field group validation differs from parent plan"
                    )
            planned.extend(group["variants"])
        if planned != variants[: len(planned)]:
            raise BatchRecoveryRequired("field group index differs from parent plan")
        if plan.get("generation_complete") is True and planned != plan.get("variants"):
            raise BatchRecoveryRequired("complete generation has unpublished variants")
        for entry in groups:
            child = self.repository.child(entry["group"])
            intent_path = child / "simulation_intent.json"
            if intent_path.is_symlink():
                raise BatchRecoveryRequired("child intent is symlinked")
            intent = read_json(intent_path)
            if intent is None:
                if intent_path.exists():
                    raise BatchRecoveryRequired("child intent is unreadable")
                failure_path = child / "execution_failure.json"
                evidence = read_json(failure_path)
                if (
                    failure_path.is_symlink()
                    or (failure_path.exists() and not isinstance(evidence, dict))
                    or any(
                        (child / name).exists() or (child / name).is_symlink()
                        for name in (
                            "simulation_raw.json",
                            "simulation_handle.json",
                            "simulation_response.json",
                            "simulation_readback.json",
                            "results.json",
                            "prereg.json",
                            "state.json",
                        )
                    )
                    or (
                        isinstance(evidence, dict)
                        and evidence.get("status") == "RECOVERY_REQUIRED"
                    )
                ):
                    raise BatchRecoveryRequired(
                        "field group has execution evidence but no readable intent"
                    )
                if (isinstance(evidence, dict)
                        and evidence.get("reason") == "simulation_budget_insufficient_family"):
                    current_remaining = self.dispatcher.remaining_budget()
                    if (group_policy != FAMILY_GROUP_POLICY
                            or type(current_remaining) is not int
                            or type(evidence.get("remaining")) is not int
                            or current_remaining > evidence["remaining"]
                            or evidence.get("status") != "UNSUBMITTED"
                            or evidence.get("group_sha256") != entry["sha256"]
                            or evidence.get("required") != entry["size"]
                            or not 0 <= evidence["remaining"] < entry["size"]
                            or BatchRepository(child).load_context() != self.repository.child_context(entry)):
                        raise BatchRecoveryRequired("invalid family budget skip evidence")
                    self.dispatcher.remember_budget_skip(child)
                    failures.append({"batch_dir": str(child),
                                     "reason": "simulation_budget_insufficient_family"})
                    continue
                if resume_published and self.repository.can_prepare(entry):
                    queued.append(entry)
                else:
                    failures.append(
                        {"batch_dir": str(child), "reason": "group not submitted"}
                    )
                continue
            if not isinstance(intent, dict):
                raise BatchRecoveryRequired("child intent is invalid")
            if BatchRepository(child).load_context() != self.repository.child_context(entry):
                raise BatchRecoveryRequired("child group lineage changed")
            self.recovery.validate_readback(child)
            if intent.get("status") in {"PREPARED", "STOPPED_BEFORE_SUBMISSION"}:
                if resume_published:
                    prepared.append(entry)
                else:
                    failures.append(
                        {"batch_dir": str(child), "reason": "group not submitted"}
                    )
                continue
            if intent.get("status") not in {
                "POSTING",
                "OUTCOME_UNKNOWN",
                "RESPONSE_RECEIVED",
                "READ_BACK",
            }:
                raise BatchRecoveryRequired("unrecognized field group intent")
            submitted.append(entry)
        return groups, planned, failures, queued, prepared, submitted

    def resume_production(self, plan):
        """Restore original readers and queue proven-unsubmitted saved work."""
        _, _, _, queued, prepared, submitted = self.inspect_plan(plan, resume_published=True)
        for entry in submitted:
            restored = self.dispatcher.restore(entry, self.recovery)
            if restored and restored.get("status") == "UNSUBMITTED":
                prepared.append(entry)
        for entry in prepared:
            if self.dispatcher.stopped():
                return
            self.dispatcher.restore(entry, self.recovery, allow_submit=True)
        self.dispatcher.publish(queued)

    def recover_and_qualify(self, plan, *, resume_published=False):
        """Validate, dispatch/read back, then qualify. Unknown groups retain their reservation."""
        groups, planned, failures, queued, prepared, submitted = self.inspect_plan(
            plan, resume_published=resume_published,
        )
        completed_by_group = dict(self._incrementally_qualified)
        budget_exhausted = self.dispatcher.budget_limited or any(
            row.get("reason") == "simulation_budget_insufficient_family" for row in failures
        )
        dispatch_error = None
        try:
            # Start original readers even when original occupancy fills the task.
            # Inspection of a proven-unsubmitted request cannot issue a POST.
            for entry in submitted:
                child = self.repository.child(entry["group"])
                if child in self.dispatcher.attempted:
                    continue
                restored = self.dispatcher.restore(entry, self.recovery)
                if restored and restored.get("status") == "UNSUBMITTED":
                    prepared.append(entry)
            if resume_published and not self.dispatcher.stopped():
                for entry in prepared:
                    if self.dispatcher.stopped():
                        break
                    self.dispatcher.restore(entry, self.recovery, allow_submit=True)
                for entry in queued:
                    if self.dispatcher.stopped():
                        break
                    self.dispatcher.enqueue(entry)
        except SimulationBudgetExceeded:
            budget_exhausted = True
        except Exception as exc:
            dispatch_error = exc
        finally:
            try:
                self.dispatcher.drain()
            except SimulationBudgetExceeded:
                budget_exhausted = True
            except Exception as exc:
                dispatch_error = self.dispatcher._blocking_error(dispatch_error, exc)
        if dispatch_error is not None and not self.dispatcher.is_isolated(dispatch_error):
            raise BatchRecoveryRequired("group dispatch requires recovery") from dispatch_error
        # No model call can delay submission or receipt collection above.
        pending_qualification = []
        for entry in groups:
            child = self.repository.child(entry["group"])
            intent = read_json(child / "simulation_intent.json")
            if entry["group"] in completed_by_group:
                continue
            if child not in self.dispatcher.failed and isinstance(intent, dict) and intent.get("status") in {
                "RESPONSE_RECEIVED", "READ_BACK"
            }:
                # Keep Case commits in original order after a mandatory GET
                # fails. The readbacks above are settled independently.
                if self._qualification_block is None:
                    try:
                        completed_by_group[entry["group"]] = self._qualify_child(
                            entry, child, attribute=(self.dispatcher.deferred
                                                    and plan.get("group_policy") == FAMILY_GROUP_POLICY
                                                    and not self.dispatcher.stopped()),
                        )
                        continue
                    except QualificationReadPending as exc:
                        if not self.dispatcher.deferred:
                            raise
                        self._defer_qualification(entry, exc)
                blocked_group, _ = self._qualification_block
                pending_qualification.append({
                    "group": entry["group"], "batch_dir": str(child),
                    "reason": "qualification_read_unavailable" if entry["group"] == blocked_group
                              else "awaiting_prior_qualification",
                    "recovery_code": "NETWORK_READ_UNAVAILABLE" if entry["group"] == blocked_group else None,
                })
        budget_exhausted = budget_exhausted or self.dispatcher.budget_limited
        failed_paths = {row["batch_dir"] for row in failures + pending_qualification}
        for entry in prepared + queued:
            child = self.repository.child(entry["group"])
            if entry["group"] not in completed_by_group and str(child) not in failed_paths:
                failures.append({"batch_dir": str(child), "reason":
                                 "simulation_budget_insufficient_family"
                                 if child in self.dispatcher.budget_skipped() else
                                 "group requires recovery" if child in self.dispatcher.failed
                                 else "group not submitted"})
        completed = [completed_by_group[key] for key in sorted(completed_by_group)]
        alpha_ids = list(
            dict.fromkeys(alpha for child in completed for alpha in child["alpha_ids"])
        )
        scope = self.repository.context.scope
        pending = []
        for entry in groups:
            child = self.repository.child(entry["group"])
            intent = read_json(child / "simulation_intent.json")
            if child in self.dispatcher.failed or (
                isinstance(intent, dict) and intent.get("status") in {"POSTING", "OUTCOME_UNKNOWN"}
            ):
                pending.append({"group": entry["group"], "batch_dir": str(child),
                                "recovery_code": self.dispatcher.failure_codes.get(child)})
        contenders = self.case_evidence.read_case(
            self.repository.context.objective, scope
        ).get("contenders", {})
        status = (
            "user_stopped"
            if self.dispatcher.stopped()
            else "unresolved"
            if pending or pending_qualification or not alpha_ids
            else "partial"
            if (
                plan.get("generation_complete") is not True
                or failures
                or plan.get("field_failures")
            )
            else "complete"
        )
        no_signal = (
            self.repository.context.field_research_version == 3
            and not self.dispatcher.stopped()
            and plan.get("generation_complete") is True
            and not groups and not planned and not plan.get("variants")
            and not plan.get("field_failures") and not pending and not pending_qualification
            and not inspect_structure_plan(self.repository.context, plan)["relationships"]
        )
        if no_signal:
            status = "no_signal_hypothesis"
        result = {
            "dataset_id": self.repository.context.dataset_id,
            "scope": scope,
            "batch_dir": str(self.repository.batch),
            "alpha_ids": alpha_ids,
            "candidate_status": "NO_SIGNAL_HYPOTHESIS" if no_signal else "CANDIDATE"
            if not pending_qualification and any(
                contenders.get(alpha, {}).get("status") == "CANDIDATE"
                for alpha in alpha_ids
            )
            else "PENDING_FULL_GATE",
            "field_research_status": status,
            **({"generation_failure_code": "GENERATION_REJECTED"}
               if status == "unresolved" and plan.get("generation_complete") is True
               and not groups and not planned and not plan.get("variants")
               and plan.get("field_failures") and not pending and not pending_qualification else {}),
            "field_failures": plan.get("field_failures", []),
            **({"field_skips": plan.get("field_skips", [])}
               if self.repository.context.field_research_version == 3 else {}),
            "attribution_status": (
                "unresolved" if any(child["attribution_status"] == "unresolved" for child in completed)
                else "pending" if pending_qualification or not completed or any(child["attribution_status"] != "complete" for child in completed)
                else "complete"
            ),
            "execution_failures": failures,
            "pending_groups": pending,
            **({"pending_qualification_groups": pending_qualification}
               if pending_qualification else {}),
            "child_batches": completed,
            "field_plan_ref": str(self.repository.plan_path),
            "generation_complete": plan.get("generation_complete") is True,
            "unpublished_variant_count": len(plan.get("variants", [])) - len(planned),
            "budget_exhausted": budget_exhausted,
        }
        if budget_exhausted and not pending and not pending_qualification:
            result["field_research_status"] = "partial"
        if plan.get("structure_plan") is not None:
            result["structure_comparisons"] = collect_structure_comparisons(plan, completed)
            structure = inspect_structure_plan(self.repository.context, plan)
            result["structure_unresolved"] = structure["unresolved"]
            if self.repository.context.field_research_version == 3:
                result["research_funnel"] = project_research_funnel(
                    plan, structure, result, published_count=len(planned),
                )
            atomic_write_json(self.repository.batch / "structure_comparisons.json", result["structure_comparisons"])
            if structure.get("mechanism_memory_contract") == MEMORY_CONTRACT:
                result["mechanism_memory"] = record_memory(self.repository.context, plan, structure, completed)
        atomic_write_json(self.repository.batch / "results.json", result)
        if pending_qualification:
            raise BatchRecoveryRequired(
                "verified readbacks retained; ordered qualification requires recovery",
                code="NETWORK_READ_UNAVAILABLE",
            ) from self._qualification_block[1]
        if pending:
            raise BatchRecoveryRequired(
                "saved completed groups; pending groups retain the original batch reservation"
            ) from self.dispatcher._blocking_error(dispatch_error, self.dispatcher._recovery_error)
        self.batches.finish_field_batch(self.repository.batch)
        return result
