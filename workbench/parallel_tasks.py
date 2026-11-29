"""Multi-research workbench adapter using the existing CLI and sealed child receipts.

The parent never executes a simulation and never replays an interrupted launch.
Every task owns its configuration, registry snapshot, research records, and
agent lock; the BRAIN service owns the shared account and POST ledger.
"""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from threading import RLock, Thread
from uuid import uuid4

from alpha_research.config import save_config
from alpha_research.progress import PROGRESS_ENV
from alpha_research.state.launch_lifecycle import (
    LAUNCH_ID_ENV, LAUNCH_ROOT_ENV, PROTOCOL, lifecycle_paths, read_receipt,
)
from alpha_research.state.store import atomic_write_json, update_stop_flag
from alpha_research.state.task_workspace import TASKS_DIR, task_workspace
from alpha_research.state.writer_lock import SingleWriterLock, WriterLockError
from alpha_research.workflows.regular.campaign import load_saved_campaign, campaign_can_resume
from alpha_research.orchestration.recovery import RecoveryCoordinator
from workbench.runtime_models import (
    initialize_research_config, registry_path, checked_selection,
)


def now():
    return datetime.now(timezone.utc).isoformat()


class ParallelTasks:
    def __init__(self, root, agent_args, runtime, project):
        self.root = Path(root).resolve()
        self.agent_args = list(agent_args)
        self.runtime = runtime
        self.project = Path(project)
        self.lock = RLock()
        self.threads = {}

    def _workspace(self, task_id):
        return task_workspace(self.root, task_id)

    def _load(self, task_id):
        path = self._workspace(task_id).parent / "task.json"
        if path.is_symlink():
            raise ValueError("任务清单不能是符号链接")
        row = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(row, dict) or row.get("task_id") != task_id:
            raise ValueError("任务清单身份不一致")
        return row

    def _save(self, row):
        path = self._workspace(row["task_id"]).parent / "task.json"
        if path.is_symlink():
            raise ValueError("任务清单不能是符号链接")
        atomic_write_json(path, {**row, "updated_at": now()})

    def _log_dir(self, workspace):
        return workspace / "state" / "logs" / "workbench"

    def _args(self, workspace):
        return ["--state-root", str(workspace), "--config",
                str(workspace / "config" / "nastu_quant.json"), "--registry",
                str(workspace / "config" / "model_registry.json")]

    def _stop(self, task_id):
        return self.root / "state" / ("task-" + task_id + ".stop")

    def _refresh(self, row):
        if row["status"] not in {"queued", "running", "recovering", "execution_unknown"}:
            return row
        task_id = row["task_id"]
        active = self.threads.get(task_id)
        if active and active.is_alive():
            return row
        workspace = self._workspace(task_id)
        _, receipt, lease = lifecycle_paths(self._log_dir(workspace), row["launch_id"])
        try:
            evidence = read_receipt(receipt, row["launch_id"])
            if evidence and evidence["status"] == "exited":
                row["outcome"] = evidence["outcome"]
                # A nonzero exit does not prove platform execution settled.
                row["status"] = ("exited" if evidence["outcome"]["status"] == "exited"
                                 else "execution_unknown")
                row["local_exit_verified"] = True
            else:
                try:
                    with SingleWriterLock(lease):
                        row["status"] = "execution_unknown"
                        row["local_exit_verified"] = False
                except WriterLockError:
                    row["status"] = "execution_unknown"
                    row["local_exit_verified"] = False
                    row["old_process_may_be_running"] = True
            self._save(row)
        except (OSError, ValueError, KeyError):
            row["status"] = "execution_unknown"
            row["local_exit_verified"] = False
        return row

    def snapshot(self):
        with self.lock:
            tasks = self.root / "state" / TASKS_DIR
            rows = []
            if tasks.is_symlink():
                raise ValueError("任务目录不能是符号链接")
            if tasks.exists():
                for directory in sorted(tasks.iterdir()):
                    if not re.fullmatch(r"[0-9a-f]{32}", directory.name):
                        continue
                    if not (directory / "task.json").exists():
                        continue
                    row = self._refresh(self._load(directory.name))
                    rows.append(row)
            allocation = self.runtime.allocator.snapshot()
            pending = self.runtime.capacity_snapshot()
            for row in rows:
                task_id = row["task_id"]
                row["reserved_slots"] = allocation["allocations"].get(task_id, 0)
                if row["status"] in {"queued", "running", "recovering"}:
                    row["scheduler_state"] = ("admitted" if row["reserved_slots"] else "waiting")
                row["pending_simulations"] = pending["by_task"].get(task_id, 0)
            return {"enabled": True, "scheduler": allocation, "platform": pending,
                    "items": sorted(rows, key=lambda row: row["created_at"], reverse=True)}

    def start(self, workflow, command, selection, slots):
        if type(slots) is not int or not 1 <= slots <= 8:
            raise ValueError("回测槽位必须是 1 到 8 的整数")
        if workflow != "regular" and slots != 1:
            raise ValueError("当前 Super、优化及预检使用单槽串行执行")
        with self.lock:
            task_id = uuid4().hex
            workspace = self._workspace(task_id)
            workspace.mkdir(parents=True, exist_ok=False)
            config = initialize_research_config(self.agent_args, self.root)
            save_config(config, workspace / "config" / "nastu_quant.json")
            source = registry_path(self.agent_args, self.root)
            if source.is_symlink():
                raise ValueError("模型注册文件不能是符号链接")
            (workspace / "config" / "model_registry.json").write_bytes(source.read_bytes())
            if selection:
                pinned = checked_selection({key: selection[key] for key in ("lead", "executor")},
                                           self._args(workspace), workspace)
                if pinned != selection:
                    raise ValueError("模型配置在任务创建期间发生变化")
            row = {"schema_version": 1, "task_id": task_id, "workflow": workflow,
                   "slots": slots, "models": selection, "args": list(command),
                   "created_at": now(), "status": "queued"}
            return self._launch(row, command, workflow)

    def _launch(self, row, command, workflow):
        task_id = row["task_id"]
        workspace = self._workspace(task_id)
        launch_id = uuid4().hex
        log_dir = self._log_dir(workspace)
        log_dir.mkdir(parents=True, exist_ok=True)
        manifest, _, _ = lifecycle_paths(log_dir, launch_id)
        atomic_write_json(manifest, {"schema_version": 1, "launch_id": launch_id,
                                    "lifecycle_protocol": PROTOCOL, "status": "running",
                                    "workflow": workflow, "args": list(command),
                                    "started_at": now(), "updated_at": now()})
        row.update(launch_id=launch_id, active_workflow=workflow, status="queued",
                   stop_requested=False, local_exit_verified=False,
                   runtime_id=self.runtime.runtime_id)
        row.pop("old_process_may_be_running", None)
        self._save(row)
        thread = Thread(target=self._run, args=(dict(row), list(command)),
                        name="research-" + task_id[:8], daemon=True)
        self.threads[task_id] = thread
        try:
            thread.start()
        except RuntimeError:
            row["status"] = "execution_unknown"
            self._save(row)
            raise
        return row

    def _run(self, row, command):
        task_id = row["task_id"]
        workspace = self._workspace(task_id)
        launch_id = row["launch_id"]
        log_dir = self._log_dir(workspace)
        _, receipt, _ = lifecycle_paths(log_dir, launch_id)
        selection = row.get("models")
        argv = [sys.executable, "-B", "-m", "alpha_research", *self._args(workspace)]
        if selection:
            argv.extend(["--lead", selection["lead"], "--executor", selection["executor"]])
        argv.extend(command)
        env = dict(os.environ)
        env.update({"ALPHA_BRAIN_RUNTIME_ENDPOINT": str(self.root / "state" / "brain-runtime.json"),
                    "ALPHA_BRAIN_SHARED_ROOT": str(self.root),
                    "ALPHA_RESEARCH_TASK_ID": task_id,
                    "ALPHA_RESEARCH_TASK_LAUNCH_ID": launch_id,
                    "ALPHA_SIMULATION_SLOTS": str(row["slots"]),
                    "ALPHA_RESEARCH_LAUNCH_STOP": str(self._stop(task_id)),
                    PROGRESS_ENV: str(log_dir / (launch_id + ".jsonl")),
                    LAUNCH_ID_ENV: launch_id, LAUNCH_ROOT_ENV: str(workspace),
                    "PYTHONIOENCODING": "utf-8"})
        # Do not give the child the BRAIN file credential; all HTTP is owned
        # by the shared service. Model API credentials remain in its environment.
        env.pop("BRAIN_CREDENTIALS_FILE", None)
        try:
            with self.lock:
                latest = self._load(task_id)
                latest["status"] = "running"
                self._save(latest)
            subprocess.run(argv, cwd=self.project, env=env, stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           **({"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
                              if os.name == "nt" else {"start_new_session": True}))
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
        finally:
            with self.lock:
                try:
                    latest = self._load(task_id)
                    evidence = read_receipt(receipt, launch_id)
                    if evidence and evidence["status"] == "exited":
                        latest["outcome"] = evidence["outcome"]
                        latest["local_exit_verified"] = True
                        latest["status"] = ("exited" if evidence["outcome"]["status"] == "exited"
                                            else "execution_unknown")
                    else:
                        latest["status"] = "execution_unknown"
                    self._save(latest)
                finally:
                    self.threads.pop(task_id, None)

    def stop(self, task_id):
        with self.lock:
            row = self._refresh(self._load(task_id))
            if row["status"] not in {"queued", "running", "recovering", "execution_unknown"}:
                raise ValueError("任务已退出")
            update_stop_flag(self._stop(task_id), True)
            row["stop_requested"] = True
            self._save(row)
            return row

    def recover(self, task_id, target, workflow):
        with self.lock:
            row = self._refresh(self._load(task_id))
            if task_id in self.threads or row["status"] not in {"exited", "execution_unknown"}:
                raise ValueError("任务仍在执行")
            if workflow != row["workflow"]:
                raise ValueError("恢复流程与原任务不一致")
            workspace = self._workspace(task_id)
            manifest, _, lease = lifecycle_paths(self._log_dir(workspace), row["launch_id"])
            # Both leases must be free; never acknowledge a delayed/live child.
            with SingleWriterLock(lease), SingleWriterLock(workspace / "state" / "agent.lock"):
                if workflow == "regular":
                    _, campaign = load_saved_campaign(workspace, target)
                    if not campaign_can_resume(campaign):
                        raise ValueError("Campaign 没有可恢复批次")
                    command = ["run-campaign", "--resume-campaign=" + target]
                elif workflow in {"super", "optimization"}:
                    from workbench.serve import recovery_intent_path
                    path = recovery_intent_path(workspace, target)
                    admission = RecoveryCoordinator(workspace).inspect_target(path, expected_workflow=workflow)
                    if admission["status"] != "RECOVERABLE":
                        raise ValueError("回执不具备恢复条件")
                    command = ["recover-workflow", "--workflow=" + workflow, str(path)]
                else:
                    raise ValueError("不支持恢复预检任务")
                selection = row.get("models")
                if selection and checked_selection({key: selection[key] for key in ("lead", "executor")},
                                                    self._args(workspace), workspace) != selection:
                    raise ValueError("原模型配置已改变")
                # Invalidate old launch while its lease is held.
                saved = json.loads(manifest.read_text(encoding="utf-8"))
                atomic_write_json(manifest, {**saved, "status": "superseded"})
                update_stop_flag(self._stop(task_id), False)
            return self._launch(row, command, workflow if workflow == "regular" else workflow + "_recovery")

    def status(self, task_id):
        workspace = self._workspace(task_id)
        self._load(task_id)
        result = subprocess.run([sys.executable, "-B", "-m", "alpha_research",
                                 *self._args(workspace), "status"], cwd=self.project,
                                capture_output=True, encoding="utf-8", timeout=20, check=True)
        return json.loads(result.stdout)

    def events(self, task_id):
        from workbench.serve import recent_progress
        with self.lock:
            row = self._load(task_id)
            return recent_progress(self._log_dir(self._workspace(task_id)) /
                                   (row["launch_id"] + ".jsonl"))
