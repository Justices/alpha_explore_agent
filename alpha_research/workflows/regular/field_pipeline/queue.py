"""Expression queue, deduplication and backpressure responsibilities for the streaming Regular field pipeline."""
from alpha_research.workflows.regular.contracts import platform_settings, production_runner_variant
import time
from alpha_research.progress import write_progress
from alpha_research.state.store import atomic_write_json, read_json
from alpha_research.workflows.regular.errors import ResearchError, BatchRecoveryRequired
from alpha_research.workflows.regular.field_pipeline.common import _sha, GROUP_SIZE, MAX_SLOTS


class ExpressionQueueMixin:
    def _group(self, entry):
        index = entry.get("group")
        if type(index) is not int or index < 1:
            raise BatchRecoveryRequired("invalid field group index")
        expected = self.batch / "execution_plans" / f"{index:04d}.json"
        if (entry.get("ref") != str(expected.relative_to(self.batch))
                or expected.is_symlink() or not expected.is_file()
                or _sha(expected) != entry.get("sha256")):
            raise BatchRecoveryRequired("field group fingerprint changed")
        group = read_json(expected)
        if (not isinstance(group, dict) or group.get("group") != index
                or group.get("dataset_id") != self.context["dataset_id"]
                or group.get("simulation_settings") != platform_settings(self.context["scope"])
                or not isinstance(group.get("variants"), list)
                or not 1 <= len(group["variants"]) <= GROUP_SIZE
                or len(group["variants"]) != entry.get("size")):
            raise BatchRecoveryRequired("field group settings or variants changed")
        return expected, group
    
    def _wait_slot(self):
        deadline = time.monotonic() + 1200
        waiting = False
        while True:
            if self._abort.is_set() or self._stopped():
                raise ResearchError("stop requested while waiting for a simulation slot")
            if self.failed:
                raise BatchRecoveryRequired("a simulation job requires recovery")
            if len(self.jobs) >= self.slots:
                if not waiting:
                    write_progress("研究槽位已满，等待任一回测完成")
                    waiting = True
                self.collect(wait_seconds=2)
            else:
                slots = self.agent.gateway.call("simulation_slots")
                if (not isinstance(slots, dict) or slots.get("limit") != MAX_SLOTS
                        or type(slots.get("available")) is not int):
                    raise ResearchError("simulation slot state unavailable")
                if slots["available"] > 0:
                    return
                if not waiting:
                    write_progress("账户回测槽位已满，等待可用槽位")
                    waiting = True
                if self.jobs:
                    self.collect(wait_seconds=2)
                else:
                    time.sleep(2)
            if time.monotonic() >= deadline:
                raise BatchRecoveryRequired("simulation slot wait timed out; reconcile pending jobs")
    
    def _enqueue(self, entry):
        path, group = self._group(entry)
        child = self._child(entry["group"])
        ctx = self.context
        child_context = {key: ctx[key] for key in (
            "objective", "research_type", "scope", "dataset_id", "research_id",
            "platform_case_key", "platform_run_id", "started_at")}
        child_context.update(field_plan_ref=str(path), field_plan_sha256=entry["sha256"],
                             execution_group=entry["group"])
        if child.exists():
            raise BatchRecoveryRequired("field child already exists; explicit recovery required")
        self._wait_slot()
        if self._abort.is_set() or self._stopped():
            raise ResearchError("stopped before preparing simulation group")
        atomic_write_json(child / "batch_context.json", child_context)
        self.agent.gateway.call("set_case", case_key=ctx["platform_case_key"],
                                run_id=ctx["platform_run_id"])
        variants = group["variants"]
        expressions = [item["expression"] for item in variants]
        settings = group["simulation_settings"]
        validation = group["validation"]
        try:
            self.agent.simulation_cache.ensure_uncached(
                expressions, ctx["dataset_id"], ctx["scope"], settings, child,
                label="production simulation")
        except ResearchError:
            # Only a proven VOID draft can be skipped without losing an
            # uncertain submission. A cache/provider failure otherwise pauses.
            if (child / "void.json").is_file() and not (child / "simulation_intent.json").exists():
                atomic_write_json(child / "execution_failure.json", {
                    "status": "UNSUBMITTED", "reason": "pre-submission cache admission rejected"})
                write_progress(f"第 {entry['group']} 组回测前去重未通过，未占用槽位")
                return False
            raise
        used_fields = {field_id for verdict in validation.values() for field_id in verdict["fields"]}
        proposal = {
            "hypothesis": "\n".join(item["research"]["idea"] for item in variants),
            "failure_criterion": "\n".join(item["research"]["failure_criterion"] for item in variants),
            "field_generation_tags": list(dict.fromkeys(item["field_id"] for item in variants)),
        }
        prereg = {
            "objective": ctx["objective"], "dataset_id": ctx["dataset_id"],
            "research_type": "REGULAR", "dataset_selection": ctx["dataset_selection"],
            "scope": ctx["scope"], "probe_plan": {"probes": []},
            "fields": [row for row in ctx["fields"]
                       if isinstance(row, dict) and row.get("id") in used_fields],
            "field_plan_ref": str(path), "field_plan_sha256": entry["sha256"],
            "proposal": proposal, "variants": variants, "simulation_settings": settings,
            "validation": validation,
            "operator_counts": {expr: verdict["operator_count"] for expr, verdict in validation.items()},
        }
        runner_variants = [production_runner_variant(
            proposal, item, ctx["dataset_id"], number)
            for number, item in enumerate(variants, start=1)]
        try:
            if self._abort.is_set() or self._stopped():
                self.agent.batches.void_batch(child, "stopped before preparing submission intent")
                atomic_write_json(child / "execution_failure.json", {
                    "status": "UNSUBMITTED", "reason": "stopped before submission intent"})
                return False
            result = self.agent.simulation.execute(
                child, prereg, runner_variants, ctx["platform_case_key"],
                ctx["platform_run_id"], deferred=True)
            if (not isinstance(result, dict) or result.get("status") != "SUBMITTED"
                    or not isinstance(result.get("job_id"), str) or not result["job_id"]
                    or result["job_id"] in self.jobs):
                raise BatchRecoveryRequired("simulation submit receipt is unavailable")
        except Exception as exc:
            # A missing receipt is not proof that no POST occurred. Preserve
            # the child identity and stop dispatch until explicit recovery.
            self.failed.append(child)
            atomic_write_json(child / "execution_failure.json", {
                "status": "RECOVERY_REQUIRED", "batch_dir": str(child),
                "reason": "deferred submission outcome unresolved",
                "exception_type": type(exc).__name__,
            })
            raise BatchRecoveryRequired("deferred submission requires recovery") from exc
        self.jobs[result["job_id"]] = child
        write_progress(f"在途回测组 {len(self.jobs)}/{self.slots} · 已提交第 {entry['group']} 组 · {len(variants)} 条表达式")
        return True
