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
from queue import Queue, Empty, Full
from threading import Event, Thread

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
        self._queue = Queue(maxsize=2 * self.slots)
        self._producer_done = Event()
        self._abort = Event()
        self._consumer = None
        self._consumer_error = None
        self._generation_complete = False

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
        # The group files and parent index are the durable queue. The in-memory
        # queue contains only references and can be reconstructed from the plan.
        # The producer never calls a platform simulation command.
        if new_groups:
            self._start_consumer()
        for entry in new_groups:
            while True:
                self._check_consumer()
                if self._stopped():
                    raise ResearchError("stopped while publishing simulation groups")
                try:
                    self._queue.put(entry, timeout=0.2)
                    break
                except Full:
                    continue
        self._check_consumer()
        if final:
            self._generation_complete = True
            self._producer_done.set()

    def _check_consumer(self):
        if self._consumer_error is not None or self.failed:
            raise BatchRecoveryRequired("simulation consumer requires recovery") from self._consumer_error

    def _start_consumer(self):
        if self._consumer is None:
            self._consumer = Thread(target=self._consume, name="regular-group-dispatch")
            self._consumer.start()

    def _consume(self):
        """One dispatcher owns all job IDs; Runtime workers poll independently.

        The producer owns the model/recorder; the dispatcher only uses the
        existing deferred preregistration/transport path. Qualification is
        performed on the research thread after the dispatcher has joined.
        """
        try:
            while True:
                if self._abort.is_set() or self._stopped() or self.failed:
                    break
                try:
                    entry = self._queue.get(timeout=0.2)
                except Empty:
                    if self._producer_done.is_set():
                        break
                    self.collect(wait_seconds=0)
                    continue
                try:
                    if self._abort.is_set() or self._stopped():
                        break
                    self._enqueue(entry)
                    self.collect(wait_seconds=0)
                finally:
                    self._queue.task_done()
        except Exception as exc:
            self._consumer_error = exc
        finally:
            # On any stop or error, do not dispatch further groups; preserve
            # their published plans and settle only already submitted jobs.
            try:
                self._drain_jobs()
            except Exception as exc:
                if self._consumer_error is None:
                    self._consumer_error = exc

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
            self.agent._ensure_expressions_uncached(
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
        runner_variants = [self.agent._production_runner_variant(
            proposal, item, ctx["dataset_id"], number)
            for number, item in enumerate(variants, start=1)]
        try:
            if self._abort.is_set() or self._stopped():
                self.agent.void_batch(child, "stopped before preparing submission intent")
                atomic_write_json(child / "execution_failure.json", {
                    "status": "UNSUBMITTED", "reason": "stopped before submission intent"})
                return False
            result = self.agent._execute_production(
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
        child = self.jobs[job_id]
        try:
            if response.get("status") != "COMPLETE":
                raise BatchRecoveryRequired("deferred simulation result unresolved")
            raw = self.agent._normalize_runner_result(response.get("result"))
            if not isinstance(raw, dict) or raw.get("error"):
                raise BatchRecoveryRequired("deferred simulation result is unreadable")
            atomic_write_json(child / "simulation_raw.json", raw)
        except Exception as exc:
            self.failed.append(child)
            atomic_write_json(child / "execution_failure.json", {
                "status": "RECOVERY_REQUIRED", "batch_dir": str(child),
                "reason": "deferred simulation result unresolved",
                "exception_type": type(exc).__name__,
            })
        else:
            write_progress(f"回测结果已保存 · 可继续分配槽位 · {child.name}")
        finally:
            # The gateway has consumed the terminal receipt; retry recovery
            # from durable intent, never collect the same job twice.
            self.jobs.pop(job_id, None)
        # No further POST after an uncertain result.

    def _drain_jobs(self):
        while self.jobs:
            self.collect(wait_seconds=2)
        if self.failed:
            raise BatchRecoveryRequired("one or more deferred simulations require recovery")

    def drain(self):
        if self._consumer is None:
            return self._drain_jobs()
        # Called from field_plan finally: a failed/incomplete model round must
        # never dispatch remaining queued work automatically.
        if not self._generation_complete:
            self._abort.set()
        self._producer_done.set()
        self._consumer.join()
        self._check_consumer()

    def _qualify_child(self, entry, child):
        child_context = read_json(child / "batch_context.json")
        path, _ = self._group(entry)
        if (not isinstance(child_context, dict)
                or child_context.get("field_plan_ref") != str(path)
                or child_context.get("field_plan_sha256") != entry["sha256"]
                or any(child_context.get(key) != self.context[key] for key in
                       ("research_id", "scope", "dataset_id", "platform_case_key", "platform_run_id"))):
            raise BatchRecoveryRequired("child group lineage changed")
        self.agent.gateway.call("set_case", case_key=self.context["platform_case_key"],
                                run_id=self.context["platform_run_id"])
        result = self.agent.recover(child)
        return {"batch_dir": str(child), "alpha_ids": result["alpha_ids"],
                "candidate_status": result["candidate_status"],
                "attribution_status": result.get("attribution_status", "complete")}

    def recover_and_qualify(self, plan, *, resume_published=False):
        """Audit submitted groups first. Only explicit Campaign resume may start queued work."""
        groups = plan.get("groups")
        variants, validation = plan.get("variants"), plan.get("validation")
        if (not isinstance(groups, list) or not isinstance(variants, list)
                or not isinstance(validation, dict)
                or plan.get("dataset_id") != self.context["dataset_id"]
                or plan.get("simulation_settings") != self.agent._platform_settings(self.context["scope"])
                or type(plan.get("generation_complete")) is not bool):
            raise BatchRecoveryRequired("streaming field plan identity or group index invalid")
        completed_by_group, failures = {}, []
        planned, queued, prepared = [], [], []
        for index, entry in enumerate(groups, start=1):
            if not isinstance(entry, dict) or entry.get("group") != index:
                raise BatchRecoveryRequired("field groups are not contiguous")
            _, group = self._group(entry)
            for variant in group["variants"]:
                expression = variant.get("expression") if isinstance(variant, dict) else None
                if (not isinstance(expression, str) or expression not in validation
                        or not isinstance(group.get("validation"), dict)
                        or group["validation"].get(expression) != validation[expression]):
                    raise BatchRecoveryRequired("field group validation differs from parent plan")
            planned.extend(group["variants"])
        if planned != variants[:len(planned)]:
            raise BatchRecoveryRequired("field group index differs from parent plan")
        if plan.get("generation_complete") is True and planned != plan.get("variants"):
            raise BatchRecoveryRequired("complete generation has unpublished variants")
        try:
            for entry in groups:
                child = self._child(entry["group"])
                intent_path = child / "simulation_intent.json"
                if intent_path.is_symlink():
                    raise BatchRecoveryRequired("child intent is symlinked")
                intent = read_json(intent_path)
                if intent is None:
                    if intent_path.exists():
                        raise BatchRecoveryRequired("child intent is unreadable")
                    failure_path = child / "execution_failure.json"
                    evidence = read_json(failure_path)
                    if (failure_path.is_symlink()
                            or (failure_path.exists() and not isinstance(evidence, dict))
                            or any((child / name).exists() for name in
                                   ("simulation_raw.json", "results.json", "prereg.json", "state.json"))
                            or (isinstance(evidence, dict)
                                and evidence.get("status") == "RECOVERY_REQUIRED")):
                        raise BatchRecoveryRequired("field group has execution evidence but no readable intent")
                    if resume_published and not child.exists():
                        queued.append(entry)
                    else:
                        failures.append({"batch_dir": str(child), "reason": "group not submitted"})
                    continue
                if not isinstance(intent, dict):
                    raise BatchRecoveryRequired("child intent is invalid")
                if intent.get("status") in {"PREPARED", "STOPPED_BEFORE_SUBMISSION"}:
                    if resume_published:
                        prepared.append(entry)
                    else:
                        failures.append({"batch_dir": str(child), "reason": "group not submitted"})
                    continue
                if intent.get("status") not in {"SUBMITTING", "READ_BACK"}:
                    raise BatchRecoveryRequired("unrecognized field group intent")
                completed_by_group[entry["group"]] = self._qualify_child(entry, child)
            # A possibly submitted group must settle before a new POST.
            if resume_published and not self._stopped():
                for entry in prepared:
                    if self._stopped():
                        break
                    self._wait_slot()
                    completed_by_group[entry["group"]] = self._qualify_child(
                        entry, self._child(entry["group"]))
                try:
                    for entry in queued:
                        if self._stopped():
                            break
                        self._enqueue(entry)
                finally:
                    self.drain()
                for entry in queued:
                    child = self._child(entry["group"])
                    if (child / "simulation_intent.json").is_file():
                        completed_by_group[entry["group"]] = self._qualify_child(entry, child)
            failed_paths = {row["batch_dir"] for row in failures}
            for entry in prepared + queued:
                child = str(self._child(entry["group"]))
                if entry["group"] not in completed_by_group and child not in failed_paths:
                    failures.append({"batch_dir": child, "reason": "group not submitted"})
        finally:
            self.agent._begin_session(self.context["research_id"])
            self.agent.recorder.bind_batch(self.batch)
        completed = [completed_by_group[key] for key in sorted(completed_by_group)]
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
