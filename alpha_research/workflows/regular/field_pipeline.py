"""Bounded producer/consumer pipeline for ordinary Regular field research.

The producer is the existing model/validation loop. Each published group is
immutable, with its own preregistration and intent. The driver owns concurrent
remote polling; this module owns backpressure and serial research qualification.
No shared ResearchAgent state is used from worker threads.
"""
import hashlib
import os
import time
from pathlib import Path

from alpha_research.progress import write_progress
from alpha_research.state.store import atomic_write_json, read_json
from alpha_research.workflows.regular.errors import ResearchError, BatchRecoveryRequired

MAX_SLOTS = 8
GROUP_SIZE = 8


def research_slots(value=None):
    raw = os.environ.get("ALPHA_SIMULATION_SLOTS", "8") if value is None else str(value)
    if raw not in {str(i) for i in range(1, MAX_SLOTS + 1)}:
        raise ResearchError("ALPHA_SIMULATION_SLOTS must be an integer from 1 to 8")
    return int(raw)


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class StreamingFieldPipeline:
    def __init__(self, agent, batch_dir, context):
        self.agent = agent
        self.batch = Path(batch_dir)
        self.context = context
        self.plan_path = self.batch / "field_research_plan.json"
        self.groups = []
        self.jobs = {}
        self.failed = []
        self.slots = research_slots(getattr(agent, "simulation_slots", None))

    def _stopped(self):
        return bool(self.agent.stop_flag and self.agent.stop_flag.exists())

    def _child(self, index):
        suffix = hashlib.sha256(f"{self.batch.name}:{index}".encode()).hexdigest()[:8]
        return self.batch / "execution" / f"{self.batch.name[:-8]}{suffix}"

    def publish(self, *, target_fields, variants, validation, failures, final=False):
        """Publish complete groups before dispatch, leaving fewer than 8 queued."""
        if self._stopped():
            raise ResearchError("stopped before producing another simulation group")
        settings = self.agent._platform_settings(self.context["scope"])
        new_groups = []
        offset = sum(row["size"] for row in self.groups)
        while len(variants) - offset >= GROUP_SIZE or (final and len(variants) > offset):
            index = len(self.groups) + 1
            items = variants[offset:offset + GROUP_SIZE]
            path = self.batch / "execution_plans" / f"{index:04d}.json"
            if path.exists() or path.is_symlink():
                raise BatchRecoveryRequired("field execution group already published")
            atomic_write_json(path, {
                "schema_version": 1, "group": index,
                "dataset_id": self.context["dataset_id"], "simulation_settings": settings,
                "variants": items,
                "validation": {item["expression"]: validation[item["expression"]] for item in items},
            })
            entry = {"group": index, "size": len(items),
                     "ref": str(path.relative_to(self.batch)), "sha256": _sha(path)}
            self.groups.append(entry)
            new_groups.append(entry)
            offset += len(items)
        # The index is committed before any POST; a crash never loses the
        # group identity or allows a changed plan to be re-used.
        atomic_write_json(self.plan_path, {
            "schema_version": 2, "dataset_id": self.context["dataset_id"],
            "simulation_settings": settings, "target_field_ids": target_fields,
            "variants": variants, "validation": validation, "field_failures": failures,
            "groups": self.groups, "generation_complete": final,
            "simulation_slots": self.slots,
        })
        for entry in new_groups:
            self._enqueue(entry)
        # Collect finished jobs without waiting before the next model decision.
        self.collect(wait_seconds=0)
        if self.failed:
            raise BatchRecoveryRequired("a simulation job requires recovery")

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
                or group.get("simulation_settings") != self.agent._platform_settings(self.context["scope"])
                or not isinstance(group.get("variants"), list)
                or not 1 <= len(group["variants"]) <= GROUP_SIZE
                or len(group["variants"]) != entry.get("size")):
            raise BatchRecoveryRequired("field group settings or variants changed")
        return expected, group

    def _wait_slot(self):
        deadline = time.monotonic() + 1200
        while True:
            if self._stopped():
                raise ResearchError("stop requested while waiting for a simulation slot")
            if self.failed:
                raise BatchRecoveryRequired("a simulation job requires recovery")
            if len(self.jobs) >= self.slots:
                self.collect(wait_seconds=2)
            else:
                slots = self.agent.gateway.call("simulation_slots")
                if (not isinstance(slots, dict) or slots.get("limit") != MAX_SLOTS
                        or type(slots.get("available")) is not int):
                    raise ResearchError("simulation slot state unavailable")
                if slots["available"] > 0:
                    return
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
        atomic_write_json(child / "batch_context.json", child_context)
        self.agent.gateway.call("set_case", case_key=ctx["platform_case_key"],
                                run_id=ctx["platform_run_id"])
        variants = group["variants"]
        expressions = [item["expression"] for item in variants]
        settings = group["simulation_settings"]
        validation = group["validation"]
        self.agent._ensure_expressions_uncached(
            expressions, ctx["dataset_id"], ctx["scope"], settings, child,
            label="production simulation")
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
        runner_variants = [self.agent._production_runner_variant(
            proposal, item, ctx["dataset_id"], number)
            for number, item in enumerate(variants, start=1)]
        result = self.agent._execute_production(
            child, prereg, runner_variants, ctx["platform_case_key"],
            ctx["platform_run_id"], deferred=True)
        if (not isinstance(result, dict) or result.get("status") != "SUBMITTED"
                or not isinstance(result.get("job_id"), str) or result["job_id"] in self.jobs):
            raise BatchRecoveryRequired("simulation submit receipt is unavailable")
        self.jobs[result["job_id"]] = child
        write_progress(f"回测槽位 {len(self.jobs)}/{self.slots} · 已提交第 {entry['group']} 组 · {len(variants)} 条表达式")

    def collect(self, *, wait_seconds):
        if not self.jobs:
            return
        response = self.agent.gateway.call(
            "collect_simulation_job", job_ids=list(self.jobs), wait_seconds=wait_seconds)
        if not isinstance(response, dict):
            raise BatchRecoveryRequired("simulation collector returned unreadable result")
        if response.get("status") == "PENDING":
            return
        job_id = response.get("job_id")
        if job_id not in self.jobs:
            raise BatchRecoveryRequired("simulation collector returned unknown job")
        child = self.jobs.pop(job_id)
        if response.get("status") == "COMPLETE":
            raw = self.agent._normalize_runner_result(response.get("result"))
            atomic_write_json(child / "simulation_raw.json", raw)
            write_progress(f"回测结果已保存 · 可继续分配槽位 · {child.name}")
        else:
            self.failed.append(child)
            atomic_write_json(child / "execution_failure.json", {
                "status": "RECOVERY_REQUIRED", "batch_dir": str(child),
                "reason": "deferred simulation result unresolved",
            })
        # No further POST after an uncertain result.

    def drain(self):
        while self.jobs:
            self.collect(wait_seconds=2)
        if self.failed:
            raise BatchRecoveryRequired("one or more deferred simulations require recovery")

    def recover_and_qualify(self, plan):
        """Serially audit completed children; never auto-post unstarted groups."""
        groups = plan.get("groups")
        if not isinstance(groups, list):
            raise BatchRecoveryRequired("streaming field group index unavailable")
        completed, failures = [], []
        planned = []
        for index, entry in enumerate(groups, start=1):
            if not isinstance(entry, dict) or entry.get("group") != index:
                raise BatchRecoveryRequired("field groups are not contiguous")
            _, group = self._group(entry)
            planned.extend(group["variants"])
        if planned != plan.get("variants", [])[:len(planned)]:
            raise BatchRecoveryRequired("field group index differs from parent plan")
        if plan.get("generation_complete") is True and planned != plan.get("variants"):
            raise BatchRecoveryRequired("complete generation has unpublished variants")
        try:
            for entry in groups:
                child = self._child(entry["group"])
                intent = read_json(child / "simulation_intent.json")
                if intent is None:
                    if (child / "simulation_intent.json").exists():
                        raise BatchRecoveryRequired("child intent is unreadable")
                    failures.append({"batch_dir": str(child), "reason": "group not submitted"})
                    continue
                if not isinstance(intent, dict):
                    raise BatchRecoveryRequired("child intent is invalid")
                if intent.get("status") in {"PREPARED", "STOPPED_BEFORE_SUBMISSION"}:
                    failures.append({"batch_dir": str(child), "reason": "group not submitted"})
                    continue
                # Verify the immutable group link before replaying only the
                # existing runner result / audit. No new POST in this path.
                child_context = read_json(child / "batch_context.json")
                if (not isinstance(child_context, dict)
                        or child_context.get("field_plan_sha256") != entry["sha256"]
                        or child_context.get("research_id") != self.context["research_id"]):
                    raise BatchRecoveryRequired("child group lineage changed")
                self.agent.gateway.call("set_case", case_key=self.context["platform_case_key"],
                                        run_id=self.context["platform_run_id"])
                result = self.agent.recover(child)
                completed.append({"batch_dir": str(child), "alpha_ids": result["alpha_ids"],
                                  "candidate_status": result["candidate_status"],
                                  "attribution_status": result.get("attribution_status", "complete")})
        finally:
            self.agent._begin_session(self.context["research_id"])
            self.agent.recorder.bind_batch(self.batch)
        alpha_ids = list(dict.fromkeys(alpha for child in completed for alpha in child["alpha_ids"]))
        scope = self.context["scope"]
        contenders = self.agent._read_case(self.context["objective"], scope).get("contenders", {})
        status = ("user_stopped" if self._stopped() else "unresolved" if not alpha_ids else
                  "partial" if (plan.get("generation_complete") is not True or failures
                                or plan.get("field_failures")) else "complete")
        result = {
            "dataset_id": self.context["dataset_id"], "scope": scope,
            "batch_dir": str(self.batch), "alpha_ids": alpha_ids,
            "candidate_status": "CANDIDATE" if any(
                contenders.get(alpha, {}).get("status") == "CANDIDATE" for alpha in alpha_ids)
                else "PENDING_FULL_GATE",
            "field_research_status": status, "field_failures": plan.get("field_failures", []),
            "attribution_status": "unresolved" if any(
                child["attribution_status"] != "complete" for child in completed)
                else "complete" if completed else "pending",
            "execution_failures": failures, "child_batches": completed,
            "field_plan_ref": str(self.plan_path),
            "generation_complete": plan.get("generation_complete") is True,
            "unpublished_variant_count": len(plan.get("variants", [])) - len(planned),
        }
        atomic_write_json(self.batch / "results.json", result)
        return result
