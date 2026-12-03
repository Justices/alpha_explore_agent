"""Simulation consumer, polling and child qualification responsibilities for the streaming Regular field pipeline."""
from alpha_research.workflows.regular.contracts import normalize_runner_result, platform_settings
from queue import Queue, Empty, Full
from alpha_research.progress import write_progress
from alpha_research.state.store import atomic_write_json, read_json
from alpha_research.workflows.regular.errors import ResearchError, BatchRecoveryRequired


class SimulationConsumerMixin:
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
            raw = normalize_runner_result(response.get("result"))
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
                or plan.get("simulation_settings") != platform_settings(self.context["scope"])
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
            self.agent.decisions.begin_session(self.context["research_id"])
            self.agent.recorder.bind_batch(self.batch)
        completed = [completed_by_group[key] for key in sorted(completed_by_group)]
        alpha_ids = list(dict.fromkeys(alpha for child in completed for alpha in child["alpha_ids"]))
        scope = self.context["scope"]
        contenders = self.agent.case_evidence.read_case(self.context["objective"], scope).get("contenders", {})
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
