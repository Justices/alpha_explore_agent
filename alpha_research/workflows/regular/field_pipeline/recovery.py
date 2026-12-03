"""Simulation consumer, polling and child qualification responsibilities for the streaming Regular field pipeline."""

from alpha_research.workflows.regular.contracts import platform_settings
from alpha_research.state.store import atomic_write_json, read_json
from alpha_research.workflows.regular.errors import BatchRecoveryRequired


class FieldGroupRecovery:
    def __init__(self, *, repository, dispatcher, recovery, gateway, case_evidence):
        self.repository = repository
        self.dispatcher = dispatcher
        self.recovery = recovery
        self.gateway = gateway
        self.case_evidence = case_evidence

    def _qualify_child(self, entry, child):
        child_context = read_json(child / "batch_context.json")
        path, _ = self.repository.load_group(entry)
        if (
            not isinstance(child_context, dict)
            or child_context.get("field_plan_ref") != str(path)
            or child_context.get("field_plan_sha256") != entry["sha256"]
            or any(
                child_context.get(key) != self.repository.context[key]
                for key in (
                    "research_id",
                    "scope",
                    "dataset_id",
                    "platform_case_key",
                    "platform_run_id",
                )
            )
        ):
            raise BatchRecoveryRequired("child group lineage changed")
        self.gateway.call(
            "set_case",
            case_key=self.repository.context["platform_case_key"],
            run_id=self.repository.context["platform_run_id"],
        )
        result = self.recovery.recover(child)
        return {
            "batch_dir": str(child),
            "alpha_ids": result["alpha_ids"],
            "candidate_status": result["candidate_status"],
            "attribution_status": result.get("attribution_status", "complete"),
        }

    def recover_and_qualify(self, plan, *, resume_published=False):
        """Audit submitted groups first. Only explicit Campaign resume may start queued work."""
        groups = plan.get("groups")
        variants, validation = plan.get("variants"), plan.get("validation")
        if (
            not isinstance(groups, list)
            or not isinstance(variants, list)
            or not isinstance(validation, dict)
            or plan.get("dataset_id") != self.repository.context["dataset_id"]
            or plan.get("simulation_settings")
            != platform_settings(self.repository.context["scope"])
            or type(plan.get("generation_complete")) is not bool
        ):
            raise BatchRecoveryRequired(
                "streaming field plan identity or group index invalid"
            )
        completed_by_group, failures = {}, []
        planned, queued, prepared = [], [], []
        for index, entry in enumerate(groups, start=1):
            if not isinstance(entry, dict) or entry.get("group") != index:
                raise BatchRecoveryRequired("field groups are not contiguous")
            _, group = self.repository.load_group(entry)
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
                        (child / name).exists()
                        for name in (
                            "simulation_raw.json",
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
                if resume_published and not child.exists():
                    queued.append(entry)
                else:
                    failures.append(
                        {"batch_dir": str(child), "reason": "group not submitted"}
                    )
                continue
            if not isinstance(intent, dict):
                raise BatchRecoveryRequired("child intent is invalid")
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
            completed_by_group[entry["group"]] = self._qualify_child(entry, child)
        # A possibly submitted group must settle before a new POST.
        if resume_published and not self.dispatcher.stopped():
            for entry in prepared:
                if self.dispatcher.stopped():
                    break
                self.dispatcher.wait_slot()
                completed_by_group[entry["group"]] = self._qualify_child(
                    entry, self.repository.child(entry["group"])
                )
            try:
                for entry in queued:
                    if self.dispatcher.stopped():
                        break
                    self.dispatcher.enqueue(entry)
            finally:
                self.dispatcher.drain()
            for entry in queued:
                child = self.repository.child(entry["group"])
                if (child / "simulation_intent.json").is_file():
                    completed_by_group[entry["group"]] = self._qualify_child(
                        entry, child
                    )
        failed_paths = {row["batch_dir"] for row in failures}
        for entry in prepared + queued:
            child = str(self.repository.child(entry["group"]))
            if entry["group"] not in completed_by_group and child not in failed_paths:
                failures.append({"batch_dir": child, "reason": "group not submitted"})
        completed = [completed_by_group[key] for key in sorted(completed_by_group)]
        alpha_ids = list(
            dict.fromkeys(alpha for child in completed for alpha in child["alpha_ids"])
        )
        scope = self.repository.context["scope"]
        contenders = self.case_evidence.read_case(
            self.repository.context["objective"], scope
        ).get("contenders", {})
        status = (
            "user_stopped"
            if self.dispatcher.stopped()
            else "unresolved"
            if not alpha_ids
            else "partial"
            if (
                plan.get("generation_complete") is not True
                or failures
                or plan.get("field_failures")
            )
            else "complete"
        )
        result = {
            "dataset_id": self.repository.context["dataset_id"],
            "scope": scope,
            "batch_dir": str(self.repository.batch),
            "alpha_ids": alpha_ids,
            "candidate_status": "CANDIDATE"
            if any(
                contenders.get(alpha, {}).get("status") == "CANDIDATE"
                for alpha in alpha_ids
            )
            else "PENDING_FULL_GATE",
            "field_research_status": status,
            "field_failures": plan.get("field_failures", []),
            "attribution_status": "unresolved"
            if any(child["attribution_status"] != "complete" for child in completed)
            else "complete"
            if completed
            else "pending",
            "execution_failures": failures,
            "child_batches": completed,
            "field_plan_ref": str(self.repository.plan_path),
            "generation_complete": plan.get("generation_complete") is True,
            "unpublished_variant_count": len(plan.get("variants", [])) - len(planned),
        }
        atomic_write_json(self.repository.batch / "results.json", result)
        return result
