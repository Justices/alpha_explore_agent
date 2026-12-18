"""Read-only task action projection and trusted recovery target selection.

The supervisor still owns execution admission, leases and recovery validation.
A projected action is advisory; it is recomputed before dispatch.
"""
from pathlib import Path
from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.state.launch_lifecycle import exit_acknowledged
from alpha_research.state.trusted_evidence import read_trusted_json
from alpha_research.simulation.intent import SimulationIntent
from alpha_research.orchestration.recovery.inspection import RecoveryInspector

from alpha_research.domain.cognition_tasks import COGNITION_WORKFLOWS
from alpha_research.domain.research_contract import current_research_contract
from alpha_research.application.queries.research.progress import ResearchProgressQuery
from alpha_research.application.task_maintenance import local_deletion_allowed
from alpha_research.orchestration.recovery.task_resume import TaskRecoveryPlanner
from alpha_research.workflows.regular.batch_catalog import BatchCatalog

ACTIVE = {"queued", "running", "recovering", "execution_unknown"}
RECOVERY_STATES = {"exited", "execution_unknown", "cancelled"}


def _versioned(row):
    return all(isinstance(row.get(key), str) and row[key] for key in ("launch_id", "revision"))


def _pinned_campaign(row):
    return (row.get("outcome") or {}).get("campaign_id") or row.get("campaign_id")


def can_request_delete(row):
    """Deleting the task does not require a recoverable research target."""
    return _versioned(row) and local_deletion_allowed(row)


def task_actions(row, binding, *, recovery_choices=None, action_versions=None, notes=None, diagnostics=None):
    """Return action-to-target mapping; never accept a browser-supplied path."""
    actions = {}
    task_id = row["task_id"]
    status = row.get("status")
    workflow = row.get("workflow")
    # Unversioned historical rows can be read, but cannot authorize mutations.
    if not _versioned(row):
        if notes is not None:
            notes.append("缺少任务执行代次或状态版本，仅允许读取")
        return actions
    confirmed = status == "execution_unknown" and exit_acknowledged(row, binding.root)
    if status in ACTIVE and not row.get("stop_requested") and not confirmed:
        actions["stop"] = task_id
    if status == "execution_unknown" and not confirmed:
        actions["acknowledge"] = task_id
    if can_request_delete(row):
        actions["delete"] = task_id
    if status not in RECOVERY_STATES:
        return actions
    compatible = current_research_contract(row)
    outcome = row.get("outcome") or {}
    if workflow in COGNITION_WORKFLOWS:
        if compatible and outcome.get("exit_code") != 0 and outcome.get("result_status") not in {"CONFLICT", "PARTIAL"}:
            actions["recover"] = task_id
        return actions
    if workflow == "regular":
        campaigns = [
            item for item in ResearchProgressQuery(binding.root).campaigns()
            if binding.owns(item["path"]) and item.get("status") != "unreadable"
        ]
        pinned = _pinned_campaign(row)
        if pinned:
            campaigns = [item for item in campaigns if item.get("campaign_id") == pinned]
        if len(campaigns) == 1:
            campaign = campaigns[0]
            target = campaign["campaign_id"]
            models = row.get("models") or {}
            check = campaign.get("model_preflight") or {}
            if diagnostics is not None:
                diagnostics.update(check, dataset_blocks=campaign.get("dataset_blocks", {}))
            if notes is not None:
                if check.get("global_error"):
                    notes.append(check["global_error"])
                elif check.get("blocked"):
                    notes.append("未结算的模型调用已隔离，恢复时仅推进其他 Dataset")
            if (compatible and status != "cancelled" and campaign.get("contract_compatible")
                    and models.get("lead") and models.get("executor") and not check.get("global_error")):
                if check.get("attribution_ready") and status == "exited":
                    actions["attribute"] = target
                if campaign.get("resumable"):
                    actions["resume"] = target
                if campaign.get("can_enable_continuation"):
                    actions["continue"] = target
            if "delete" in actions:
                actions["delete"] = target
            if campaign.get("has_summary"):
                actions["summary"] = target
            if action_versions is not None:
                for action in ("resume", "continue", "attribute", "delete"):
                    if action in actions:
                        action_versions[action] = fingerprint_json({
                            "task": task_id, "launch": row.get("launch_id"),
                            "revision": row.get("revision"), "action": action,
                            "campaign": target, "campaign_revision": campaign["campaign_revision"],
                            **({"model_preflight": check} if action != "delete" and check.get("pending") else {}),
                        })
            if (notes is not None and not check.get("global_error")
                    and not any(key in actions for key in ("resume", "continue", "attribute"))):
                notes.append("原模型快照缺失，无法继续研究" if not (models.get("lead") and models.get("executor"))
                             else "Campaign 当前无可继续的研究范围或不符合原契约")
            return actions
        if campaigns or pinned:
            if notes is not None:
                notes.append("Campaign 归属不唯一或固定证据缺失，禁止猜测恢复目标")
            return actions
    if compatible and status != "cancelled" and workflow in {"regular", "super", "optimization"}:
        pinned = outcome.get("simulation_intent_ref")
        if isinstance(pinned, str) and Path(pinned).is_absolute():
            candidates = [Path(pinned)]
            if workflow == "regular" and candidates[0].name == "simulation_intent.json":
                candidates = [candidates[0].parent]
        elif workflow == "regular":
            candidates = list(BatchCatalog(runs_root=binding.root / "runs").unfinished())
        else:
            directory = "super_runs" if workflow == "super" else "optimization"
            candidates = list((binding.root / "state/research_v1_1" / directory).glob("*_simulation_intent.json"))
        valid = {}
        inspector = RecoveryInspector(binding.root)
        for target in candidates:
            try:
                TaskRecoveryPlanner().command(binding, row, str(target), workflow)
                resolved = inspector.resolve_target(target)
                _, _, intent, fingerprint = inspector.inspect(resolved)
                # The recovery inspector supports historical artifacts. A new UI
                # action on a current task must also bind the canonical Intent,
                # including mutable receipt references and transition history.
                intent_path = resolved / "simulation_intent.json" if resolved.is_dir() else resolved
                if not resolved.is_dir() or intent_path.exists() or intent_path.is_symlink():
                    canonical = SimulationIntent.from_record(read_trusted_json(intent_path)).snapshot
                    if canonical["workflow"] != workflow or canonical["status"] != intent["status"]:
                        raise ValueError("recovery intent identity changed")
                    evidence_version = fingerprint_json(canonical)
                else:
                    # Independent field prestudy is inspected as an ordered
                    # diagnostic prefix rather than a production Intent.
                    evidence_version = fingerprint
                token = fingerprint_json({"task": task_id, "launch": row.get("launch_id"),
                                          "revision": row.get("revision"),
                                          "ref": str(resolved), "fingerprint": fingerprint,
                                          "evidence_version": evidence_version,
                                          "status": intent.get("status")})
            except (OSError, ValueError, RuntimeError, KeyError, TypeError, AttributeError):
                continue
            valid[token] = {"target": str(resolved), "label": resolved.name,
                            "run_id": intent.get("run_id"), "status": intent.get("status")}
        if len(valid) == 1:
            actions["recover"] = next(iter(valid.values()))["target"]
        if recovery_choices is not None:
            recovery_choices.update(valid)
    return actions


def resolve_task_action(row, binding, action, token=None, *, action_token=None):
    if action == "delete" and token is None and action_token is None:
        # Task identity and revision are sufficient. A supplied Campaign
        # fingerprint is still checked below, like other versioned actions.
        return row["task_id"] if can_request_delete(row) else None
    choices, versions = {}, {}
    actions = task_actions(row, binding, recovery_choices=choices, action_versions=versions)
    if action in versions or action_token is not None:
        if not isinstance(action_token, str) or versions.get(action) != action_token:
            raise ValueError("Campaign 操作证据已变化或无效，请刷新")
    if token is not None:
        if action != "recover" or not isinstance(token, str) or token not in choices:
            raise ValueError("恢复证据选择已变化或无效，请刷新")
        return choices[token]["target"]
    if action == "recover" and choices:
        raise ValueError("恢复操作必须携带当前证据选择标识，请刷新")
    return actions.get(action)


def action_projection(row, binding):
    choices, versions, notes, diagnostics = {}, {}, [], {}
    actions = task_actions(row, binding, recovery_choices=choices, action_versions=versions,
                           notes=notes, diagnostics=diagnostics)
    return {
        **({"model_preflight": diagnostics} if diagnostics else {}),
        "available_actions": [name for name in actions if name not in {"summary", "delete"}]
                             + (["delete"] if "delete" in actions else []),
        "recovery_choices": [{"token": token, **{k: v for k, v in item.items() if k != "target"}}
                             for token, item in sorted(choices.items())],
        "summary_campaign_id": actions.get("summary"),
        "can_rename": _versioned(row),
        "action_launch_id": row.get("launch_id"),
        "action_revision": row.get("revision"),
        "action_tokens": versions,
        "action_notice": ("旧执行契约不可恢复" if not current_research_contract(row) else
                          "计划任务没有恢复操作" if str(row.get("workflow", "")).endswith("_plan") else
                          "已取消任务不能重新发起研究；请按需创建新任务" if row.get("status") == "cancelled" and "recover" not in actions else
                          notes[0] if notes else
                          "没有通过校验的可恢复证据；请核对原始回执"
                          if row.get("status") in RECOVERY_STATES and not choices and not any(k in actions for k in ("recover", "resume", "continue")) else None),
    }
