"""Local research stop, recovery, acknowledgement and deletion use cases."""
from alpha_research.workflows.regular.campaign.repository import CampaignRepository
from alpha_research.state.records import ResearchRecordStore
from datetime import datetime, timezone
import json
from alpha_research.progress import write_progress
from alpha_research.orchestration.recovery import RecoveryCoordinator, RecoveryError
from alpha_research.state.operation_lock import SubmissionGateError
from alpha_research.state.store import update_stop_flag
from alpha_research.state.writer_lock import SingleWriterLock, WriterLockError
from alpha_research.state.launch_lifecycle import (
    lifecycle_paths,
)
from alpha_research.workflows.regular.campaign import campaign_can_resume
from alpha_research.application.task_configuration import checked_selection
from alpha_research.simulation.evidence_scan import inspect_local_platform_evidence
from alpha_research.orchestration.tasks.launch_evidence import (
    launch_manifest_path, write_launch_manifest,
    restore_launch_state, recovery_intent_path,
)


def research_action(launches, request, credentials):
    root, log_dir, agent_args = launches.root, launches.log_dir, launches.agent_args
    if not isinstance(request, dict) or not {"action", "id"} <= set(request):
        raise ValueError("需要研究操作和 ID")
    action, target = request["action"], request["id"]
    if action == "recover":
        if set(request) != {"action", "id", "workflow"}:
            raise ValueError("回执核对需要工作流和 Simulation Intent 路径")
        workflow = request.get("workflow")
        if not isinstance(workflow, str) or workflow not in {"super", "optimization"}:
            raise ValueError("仅支持 Super 或 Alpha 优化回执核对")
        target_path = recovery_intent_path(root, target)
        with launches.launch_lock:
            launches.refresh_restored_launch()
            if launches.launch["status"] in {"running", "execution_unknown"}:
                code, payload = 409, {"error": launches.launch.get("recovery_message") or "请等待当前任务结束"}
            else:
                try:
                    admission = RecoveryCoordinator(root).inspect_target(
                        target_path, expected_workflow=workflow)
                except (RecoveryError, OSError, TypeError, KeyError):
                    code, payload = 409, {"error": "回执证据无效或与工作流不一致；请检查原始 Intent"}
                else:
                    if admission["status"] != "RECOVERABLE":
                        code, payload = 409, {
                            "error": "已完成回执核对" if admission["status"] == "COMPLETED"
                                     else "回执核对已阻断；禁止自动重试",
                            "recovery": admission}
                    else:
                        code, payload = launches.start_workflow(
                            ["recover-workflow", f"--workflow={workflow}", str(target_path)],
                            credentials, None, workflow=f"{workflow}_recovery",
                            primary_id=str(target_path))
        return code, payload

    if action == "resume":
        if set(request) != {"action", "id", "lead", "executor"}:
            raise ValueError("恢复 Campaign 必须明确选择 Lead 与 Executor")
    elif action in {"stop", "delete", "acknowledge-interrupted"}:
        if set(request) != {"action", "id"}:
            raise ValueError("研究操作参数无效")
    else:
        raise ValueError("研究操作无效")

    with launches.launch_lock:
        launches.refresh_restored_launch()
        running = launches.launch["status"] == "running"
        if action == "acknowledge-interrupted":
            if launches.launch.get("status") != "execution_unknown" or target != launches.launch.get("launch_id"):
                code, payload = 409, {"error": "没有匹配的待核实任务"}
            else:
                acknowledged_at = datetime.now(timezone.utc).isoformat()
                try:
                    manifest, _, lease = lifecycle_paths(log_dir, target)
                    agent_lock = root / "state" / "agent.lock"
                    if agent_lock.is_symlink() or agent_lock.parent.is_symlink():
                        raise ValueError("unsafe Agent lock")
                    # Hold the launch lease while acknowledging so a
                    # delayed child cannot start after manual release.
                    with SingleWriterLock(lease), SingleWriterLock(agent_lock):
                        saved = json.loads(manifest.read_text(encoding="utf-8"))
                        platform = inspect_local_platform_evidence(root)
                        saved.update({
                            **platform,
                            "status": "interrupted_acknowledged",
                            "execution_unknown": False,
                            "recovery_required": False,
                            "acknowledged_at": acknowledged_at,
                            "updated_at": acknowledged_at,
                        })
                        write_launch_manifest(log_dir, target, saved)
                except WriterLockError:
                    code, payload = 409, {"error": "旧 Agent 或其他研究进程仍持有执行锁，不能确认退出"}
                except (OSError, ValueError):
                    code, payload = 503, {"error": "无法保存人工核实记录"}
                else:
                    # Other unresolved launch manifests may still exist.
                    restored = restore_launch_state(log_dir)
                    launches.launch.clear()
                    launches.launch.update(restored)
                    code, payload = 200, dict(launches.launch)
        elif action == "stop":
            if (launches.launch["status"] not in {"running", "execution_unknown"}
                    or target != launches.launch.get("launch_id")):
                code, payload = 409, {"error": "本次网页启动已结束或已切换"}
            elif str(launches.launch.get("workflow", "")).endswith(("_recovery", "_plan")):
                code, payload = 409, {"error": "只读核对任务不可中断"}
            else:
                try:
                    update_stop_flag(launches.launch_stop_flag(target), True)
                except (OSError, SubmissionGateError):
                    code, payload = 503, {"error": "未能设置终止标记，请重试"}
                else:
                    stopped_at = datetime.now(timezone.utc).isoformat()
                    launches.launch["stop_requested"] = True
                    launches.launch["stop_requested_at"] = stopped_at
                    launches.launch["updated_at"] = stopped_at
                    try:
                        saved = json.loads(
                            launch_manifest_path(log_dir, target).read_text(encoding="utf-8"))
                        saved.update({
                            "stop_requested": True,
                            "stop_requested_at": stopped_at,
                            "updated_at": stopped_at,
                        })
                        write_launch_manifest(log_dir, target, saved)
                    except (OSError, ValueError):
                        write_progress("终止标记已写入，但任务清单同步失败",
                                       log_dir / f"{target}.jsonl")
                    code, payload = 202, dict(launches.launch)
        elif launches.launch.get("status") == "execution_unknown":
            code, payload = 409, {"error": launches.launch.get("recovery_message",
                "旧任务执行状态未知；请先确认旧 Agent 子进程已退出。")}
        elif running:
            code, payload = 409, {"error": "请等待当前任务结束"}
        elif action == "resume":
            _, saved = CampaignRepository(root, ResearchRecordStore(root)).load(target)
            if not campaign_can_resume(saved):
                code, payload = 409, {"error": "该 Campaign 没有可继续的研究批次"}
            else:
                selected = checked_selection({
                    "lead": request.get("lead"),
                    "executor": request.get("executor"),
                }, agent_args, root)
                pinned_path = log_dir / (target + ".models.json")
                if pinned_path.exists():
                    previous = json.loads(pinned_path.read_text(encoding="utf-8"))
                    if previous != {"campaign_id": target, **selected}:
                        raise ValueError(
                            "恢复时模型选择或注册配置与原 Campaign 不一致")
                code, payload = launches.start_workflow(
                    ["run-campaign", f"--resume-campaign={target}"],
                    credentials, selected, target, workflow="regular")
        else:
            try:
                with SingleWriterLock(root / "state" / "agent.lock"):
                    CampaignRepository(root, ResearchRecordStore(root)).delete(target)
                    (log_dir / (target + ".models.json")).unlink(missing_ok=True)
            except (OSError, WriterLockError):
                code, payload = 409, {"error": "研究状态正在使用或无法保存"}
            else:
                if launches.launch.get("campaign_id") == target:
                    launches.launch.clear()
                    launches.launch["status"] = "idle"
                code, payload = 200, {"deleted": target}
    return code, payload
