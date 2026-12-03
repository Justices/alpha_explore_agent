"""Single-child launch use case with durable process outcome recovery."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
from threading import Lock, Thread
from uuid import uuid4

from alpha_research.progress import PROGRESS_ENV, write_progress
from alpha_research.state.paths import expand_path
from alpha_research.state.launch_lifecycle import (
    LAUNCH_ID_ENV, LAUNCH_ROOT_ENV, PROTOCOL, lifecycle_paths, read_receipt,
    project_outcome,
)
from alpha_research.integrations.process.transport import agent_command, agent_env
from alpha_research.orchestration.tasks.launch_evidence import (
    launch_manifest_path, write_launch_manifest,
    persist_outcome_links, restore_launch_state,
)

WORKBENCH = Path(__file__).resolve().parents[1]
PROJECT = WORKBENCH.parent


class WorkbenchLaunchService:
    """Own a single-child launch lifecycle and durable recovery state."""

    def __init__(self, root, agent_args):
        self.root = root
        self.agent_args = agent_args
        self.log_dir = root / "state" / "logs" / "workbench"
        self.launch_lock = Lock()
        self.launch = restore_launch_state(self.log_dir)
        self.restored_launch = True

    def refresh_restored_launch(self):
        if self.restored_launch and self.launch.get("status") in {"running", "execution_unknown"}:
            updated = restore_launch_state(self.log_dir)
            self.launch.clear()
            self.launch.update(updated)


    def configured_credentials_available(self):
        source = os.environ.get("BRAIN_CREDENTIALS_FILE")
        if not source:
            return False
        try:
            path = expand_path(source)
            if not path.is_absolute():
                path = PROJECT / path
            return path.is_file()
        except (OSError, ValueError):
            return False


    def launch_stop_flag(self, launch_id):
        return self.root / "state" / f"workbench-{launch_id}.stop"


    def run_workflow(self, args, credentials, log_path, selection, workflow="regular"):
        outcome = {"status": "failed", "workflow": workflow}
        stop_flag = self.launch_stop_flag(log_path.stem)
        result = None

        def safe_diagnostic(value):
            # File-mode secrets are never loaded into the workbench process;
            # raw stderr cannot be safely redacted here.
            if credentials is None:
                return ""
            text = str(value or "")
            secrets = [
                value for key, value in os.environ.items()
                if any(marker in key.upper()
                       for marker in ("KEY", "TOKEN", "PASSWORD", "SECRET", "CREDENTIAL"))
                and isinstance(value, str) and value
            ]
            secrets.extend(value for value in credentials.values()
                           if isinstance(value, str) and value)
            for secret in sorted(set(secrets), key=len, reverse=True):
                text = text.replace(secret, "[REDACTED]")
            return "\n".join(text.splitlines()[-20:])[:4000]

        try:
            write_progress("正在启动研究进程", log_path)
            command = []
            if selection:
                command.extend([
                    "--lead", selection["lead"], "--executor", selection["executor"],
                ])
            command.extend(args)
            if credentials is None:
                input_options = {"stdin": subprocess.DEVNULL}
            else:
                command.append("--brain-credentials-stdin")
                input_options = {"input": json.dumps(credentials, ensure_ascii=False)}
            # The service terminal may be interrupted independently of the
            # research child. The child-owned lease survives a service restart.
            process_options = ({"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
                               if os.name == "nt" else {"start_new_session": True})
            result = subprocess.run(
                agent_command(self.agent_args, command),
                cwd=PROJECT, env={**agent_env(), PROGRESS_ENV: str(log_path),
                                  "ALPHA_RESEARCH_LAUNCH_STOP": str(stop_flag),
                                  LAUNCH_ID_ENV: log_path.stem, LAUNCH_ROOT_ENV: str(self.root)},
                **input_options, **process_options,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                encoding="utf-8", errors="replace")
            outcome["exit_code"] = result.returncode
            if result.returncode != 0:
                diagnostic = safe_diagnostic(result.stderr)
                if diagnostic:
                    write_progress(
                        "研究子进程错误输出（已脱敏，末尾最多 20 行）：\n" + diagnostic,
                        log_path)
            outcome = project_outcome(result.returncode, result.stdout, workflow, self.root)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            diagnostic = safe_diagnostic(getattr(result, "stderr", ""))
            summary = f"研究进程异常：{type(exc).__name__}"
            if diagnostic:
                summary += "\n诊断输出（已脱敏，末尾最多 20 行）：\n" + diagnostic
            try:
                write_progress(summary[:6000], log_path)
            except (OSError, ValueError):
                pass
        finally:
            # A generic exit code 2 plus a stop flag is not proof of a
            # successful cooperative stop. Keep the actual child outcome.
            if outcome["status"] == "failed" and outcome.get("exit_code") == 0:
                outcome["result_status"] = "process_result_unreadable"
            with self.launch_lock:
                finished_at = datetime.now(timezone.utc).isoformat()
                try:
                    manifest = launch_manifest_path(self.log_dir, log_path.stem)
                    saved = json.loads(manifest.read_text(encoding="utf-8"))
                    _, receipt, _ = lifecycle_paths(self.log_dir, log_path.stem)
                    row = read_receipt(receipt, log_path.stem)
                    if row:
                        outcome.update(child_pid=row["pid"], child_started_at=row["started_at"],
                                       platform_state="NOT_VERIFIED")
                        if row["status"] != "exited":
                            outcome.update(status="execution_unknown", recovery_required=True,
                                           execution_unknown=True,
                                           process_state="LEASE_RELEASED_NO_EXIT_RECEIPT",
                                           recovery_message="Agent 异常退出，缺少终态回执；请核对平台后确认。")
                        elif row["outcome"]["status"] != "exited":
                            outcome.update(status="execution_unknown", recovery_required=True,
                                           execution_unknown=True, process_state="EXIT_VERIFIED",
                                           recovery_message="本地 Agent 已退出，但研究结果未得到验证；请核对平台回执后确认。")
                        else:
                            outcome.update(row["outcome"], process_state="EXIT_VERIFIED")
                    elif result is None:
                        outcome.update(status="execution_unknown", execution_unknown=True,
                                       recovery_required=True, process_state="START_NOT_PROVEN",
                                       recovery_message="无法证明 Agent 是否启动，请核对旧任务。")
                    saved.update(outcome)
                    saved["updated_at"] = finished_at
                    saved["finished_at"] = finished_at
                    persist_outcome_links(self.log_dir, log_path.stem, saved)
                    # Persist the terminal state before releasing the launch slot.
                    write_launch_manifest(self.log_dir, log_path.stem, saved)
                except (OSError, ValueError, TypeError, AttributeError):
                    self.restored_launch = True
                    self.launch.update(status="execution_unknown", execution_unknown=True,
                                  recovery_required=True, manifest_persist_failed=True,
                                  updated_at=finished_at,
                                  recovery_message="研究进程结果无法持久化；请核对原始证据和旧进程后人工确认。")
                else:
                    self.launch.update(outcome, updated_at=finished_at, finished_at=finished_at)
                    if outcome["status"] == "execution_unknown":
                        self.restored_launch = True
                    else:
                        try:
                            stop_flag.unlink(missing_ok=True)
                        except OSError:
                            self.launch["stop_flag_cleanup_pending"] = True
                try:
                    if self.launch["status"] == "execution_unknown":
                        write_progress("研究进程结果待核实，执行入口已阻断", log_path)
                    elif outcome["status"] == "failed":
                        code = outcome.get("exit_code")
                        write_progress(f"研究进程退出，退出码 {code}" if code is not None
                                       else "研究进程启动失败", log_path)
                    else:
                        write_progress("研究进程已结束，结果见 Agent 状态与证据记录", log_path)
                except (OSError, ValueError):
                    # Logging failure must not erase the persisted terminal state.
                    pass


    def start_workflow(self, args, credentials, selection, campaign_id=None,
                       workflow="regular", primary_id=None):
        if self.launch.get("status") == "execution_unknown":
            return 409, {"error": self.launch.get("recovery_message",
                "旧任务执行状态未知；请先确认旧 Agent 子进程已退出。")}
        self.restored_launch = False
        self.launch.clear()
        launch_id = uuid4().hex
        started_at = datetime.now(timezone.utc).isoformat()
        self.launch.update(status="running", launch_id=launch_id, workflow=workflow,
                      started_at=started_at, updated_at=started_at)
        if selection:
            self.launch.update(lead=selection["lead"], executor=selection["executor"])
        if campaign_id:
            self.launch["campaign_id"] = campaign_id
        if primary_id:
            self.launch["primary_id"] = primary_id
        log_path = self.log_dir / f"{self.launch['launch_id']}.jsonl"
        try:
            self.log_dir.mkdir(parents=True, exist_ok=True)
            log_path.touch(exist_ok=False)
            write_launch_manifest(self.log_dir, launch_id, {
                "args": args, "models": selection, "workflow": workflow,
                "primary_id": primary_id, "campaign_id": campaign_id, "status": "running",
                "lifecycle_protocol": PROTOCOL,
                "started_at": started_at, "updated_at": started_at,
            })
            Thread(target=self.run_workflow,
                   args=(args, credentials, log_path, selection, workflow),
                   daemon=True).start()
        except (OSError, RuntimeError, ValueError):
            self.launch["status"] = "failed"
            self.launch["updated_at"] = datetime.now(timezone.utc).isoformat()
            try:
                write_launch_manifest(self.log_dir, launch_id, {
                    **self.launch, "args": args, "models": selection,
                    "primary_id": primary_id, "finished_at": self.launch["updated_at"],
                })
            except (OSError, ValueError):
                self.launch.update(status="execution_unknown", recovery_required=True,
                              recovery_message="启动失败且清单无法保存，请核对旧任务。")
                self.restored_launch = True
            return 503, {"error": "无法启动研究进程"}
        return 202, dict(self.launch)
