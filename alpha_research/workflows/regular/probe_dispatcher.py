"""Field diagnostic policy for the shared simulation queue."""

from functools import partial

from alpha_research.domain.events import emit_execution_event
from alpha_research.domain.simulation_limits import GROUP_SIZE
from alpha_research.progress import write_progress
from alpha_research.simulation.budget import SimulationBudgetExceeded
from alpha_research.simulation.coordinator import SimulationStopped
from alpha_research.simulation.queue import SimulationQueue, supports_deferred
from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.workflows.regular.contracts import platform_settings
from alpha_research.workflows.regular.errors import BatchRecoveryRequired, ResearchError
from alpha_research.workflows.regular.probe_groups import probe_groups, validated_probe_prefix


class ProbeDispatcher(SimulationQueue):
    """Use probe labels as group identities, never production child directories."""

    def __init__(self, *, context, execution_context, gateway, simulation, cache,
                 slots, stop_flag, restore_probe, submission_lock=None):
        self.context = context
        self.prestudy = context.field_prestudy is not None
        campaign = (getattr(context, "field_research", False) is True
                    and str(getattr(context, "research_id", "")).startswith("regular:campaign:"))
        self.submission_lock = submission_lock if campaign else None
        super().__init__(
            gateway=gateway, slots=slots, stop_flag=stop_flag, workflow="diagnostic",
            deferred=(self.prestudy or campaign) and supports_deferred(gateway, execution_context),
        )
        self.execution_context = execution_context
        self.simulation = simulation
        self.cache = cache
        self.restore_probe = partial(restore_probe, context, execution_context=execution_context)
        self.settings = platform_settings(context.scope, probe=True)
        self.completed = {}

    def run(self, probes, *, start=0):
        if start % GROUP_SIZE or (self.prestudy and start):
            raise ResearchError("recovered diagnostic prefix is incomplete")
        groups = probe_groups(probes, start=start)
        states = validated_probe_prefix(self.context, groups) if self.prestudy else {}
        self.gateway.call("validate_simulation_settings", settings=self.settings)
        new = groups[len(states):]
        if new:
            self.cache.ensure_uncached(
                [expr for group in new for expr in group.expressions],
                self.context.dataset_id, self.context.scope, self.settings,
                self.context.batch_dir, label="diagnostic probes",
            )
        pending = []
        try:
            # Inspect the entire prefix before starting any reader. Restore all
            # existing readers before allowing a proven-unsubmitted POST.
            for group in groups[:len(states)]:
                if states[group.name] in {"PREPARED", "STOPPED_BEFORE_SUBMISSION"}:
                    pending.append(group)
                    continue
                result = self.restore_original(group, self.restore_probe)
                if result and result.get("status") == "UNSUBMITTED":
                    pending.append(group)
            entries = [{"group": group, "resume": True} for group in pending]
            entries.extend({"group": group, "resume": False} for group in new)
            if self.deferred:
                self.publish(entries, final=True)
            else:
                # A controlled or synchronous port stays on the calling thread.
                for entry in entries:
                    self.enqueue(entry)
        finally:
            if self.deferred:
                self.drain()
        if len(self.completed) != len(groups):
            raise BatchRecoveryRequired("diagnostic queue stopped before all groups were verified")
        if states:
            emit_execution_event(self.execution_context, "regular.probe_recovery_completed",
                                 research_id=self.context.research_id, batch_ref=str(self.context.batch_dir),
                                 recovered_probe_count=sum(len(g.probes) for g in groups[:len(states)]))
        return [{"probe": probe, "simulation": row}
                for group in groups for probe, row in zip(group.probes, self.completed[group.name])]

    def _event(self, group, event, **extra):
        emit_execution_event(
            self.execution_context, "regular." + event, research_id=self.context.research_id,
            dataset_id=self.context.dataset_id, batch_ref=str(self.context.batch_dir),
            probe_batch=group.name, **extra,
        )

    def enqueue(self, entry):
        group = entry["group"]
        if entry["resume"]:
            return self.restore_original(group, self.restore_probe, allow_submit=True)
        # Deferred consumers stop at the queue boundary. On the synchronous
        # path the coordinator first records the intent, then checks the stop
        # signal before budget reservation or POST, preserving recovery proof.
        with self.admission(ready_head=True):
            return self._submit_group(group)

    def _submit_group(self, group):
        ctx = self.context
        binding = ctx.platform_binding
        if not binding.case_key or not binding.run_id:
            raise ResearchError("diagnostic batch lacks its local platform case reference")
        variants = group.variants(ctx.dataset_id)
        self.simulation.prepare_probe(
            ctx.batch_dir, label=group.name, variants=variants, settings=self.settings,
            dataset_id=ctx.dataset_id, runner={
                "case_key": binding.case_key, "run_id": binding.run_id,
                "batch_id": ctx.batch_dir.name, "label": group.name,
            },
        )
        self._event(group, "probe_simulation_intent_prepared", expression_count=len(variants),
                    simulation_intent_ref=str(ctx.batch_dir / f"{group.name}_intent.json"))
        self._event(group, "probe_simulation_posting")
        try:
            result = self.simulation.submit(
                variants, self.settings, ctx.dataset_id, ctx.batch_dir, group.name,
                deferred=self.deferred,
            )
            if self.deferred:
                self._register_handle(result, group)
                write_progress(f"字段预研 · {group.name} 已派发 {len(variants)} 条表达式 · "
                               f"在途 {len(self.jobs)}/{self.slots} 组")
            else:
                self._remember_readback(group, result)
        except SimulationBudgetExceeded:
            emit_execution_event(self.execution_context, "regular.simulation_budget_exhausted",
                                 batch_ref=str(ctx.batch_dir), submitted=False)
            raise
        except Exception as exc:
            if isinstance(exc.__cause__, SimulationStopped):
                raise
            self.record_failure(group, exc, "diagnostic submission unresolved")
            if not self.is_isolated(exc):
                raise

    def _write_failure(self, child, exc, reason, code):
        self.simulation.mark_unresolved(self.context.batch_dir, child.name)
        self._event(child, "probe_simulation_outcome_unknown", exception_type=type(exc).__name__,
                    simulation_intent_ref=str(self.context.batch_dir / f"{child.name}_intent.json"))

    def _collect_result(self, child, result):
        return self.simulation.collect(self.context.batch_dir, result, label=child.name)

    def _remember_readback(self, child, raw):
        if not isinstance(raw, dict) or raw.get("error"):
            raise ResearchError("diagnostic simulation unresolved; do not resubmit")
        rows = raw.get("alpha_results")
        if (not isinstance(rows, list) or len(rows) != len(child.probes)
                or child.name in self.completed):
            raise BatchRecoveryRequired("diagnostic children unresolved or repeated")
        if self.prestudy and [row.get("expression") for row in rows] != child.expressions:
            raise BatchRecoveryRequired("diagnostic group response differs from frozen plan")
        ctx = self.context
        evidence = {"response_ref": str(ctx.batch_dir / f"{child.name}_raw.json"),
                    "response_sha256": fingerprint_json(raw)}
        self._event(child, "probe_simulation_response_received", **evidence)
        self.cache.record_probe_batch(ctx.dataset_id, ctx.scope, child.expressions, rows, self.settings)
        self._event(child, "probe_simulation_readback_committed", **evidence,
                    simulation_intent_ref=str(ctx.batch_dir / f"{child.name}_intent.json"))
        self.completed[child.name] = rows
