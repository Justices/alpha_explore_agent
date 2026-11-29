"""Multi-research workbench adapter using the existing CLI and sealed child receipts.

The parent never executes a simulation and never replays an interrupted launch.
Every task owns its configuration, registry snapshot, research records, and
agent lock; the BRAIN service owns the shared account and POST ledger.
"""
from collections import deque
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from threading import RLock, Thread, Event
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
from alpha_research.integrations.brain.scheduler import can_allocate, effective_capacity, SlotAdmissionError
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
        self.pending = deque()
        self.closed = False
        self.queue_paused = False
        self._restore_waiting()
        self._wake = Event()
        self._scheduler = Thread(target=self._schedule, name="research-admission", daemon=True)
        self._scheduler.start()

    def _restore_waiting(self):
        directory = self.root / "state" / TASKS_DIR
        if directory.is_symlink():
            raise ValueError("任务目录不能是符号链接")
        if not directory.exists():
            return
        rows = []
        for item in directory.iterdir():
            if not re.fullmatch(r"[0-9a-f]{32}", item.name) or not (item / "task.json").is_file():
                continue
            row = self._load(item.name)
            if row["status"] == "queued":
                workspace = self._workspace(item.name)
                manifest, receipt, lease = lifecycle_paths(self._log_dir(workspace), row["launch_id"])
                with SingleWriterLock(lease):
                    saved = json.loads(manifest.read_text(encoding="utf-8"))
                    if saved.get("status") == "queued" and read_receipt(receipt, row["launch_id"]) is None:
                        rows.append(row)
                    else:
                        row["status"] = "execution_unknown"
                        self._save(row)
        self.pending.extend(row["task_id"] for row in sorted(rows, key=lambda x: (x.get("queued_at", x["created_at"]), x["task_id"])))
        # Restart is not authorization to run model calls; explicitly resume queue.
        self.queue_paused = bool(rows)

    def _schedule(self):
        while not self._wake.wait(0.5):
            with self.lock:
                if self.closed:
                    return
                try:
                    self._dispatch()
                except (OSError, ValueError, RuntimeError):
                    # Fail closed, expose queued tasks rather than launching past
                    # unreadable state. A later status request can report it.
                    self.queue_paused = True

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
        if task_id in self.pending or (active and active.is_alive()):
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
            self._dispatch()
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
            allocation["effective_available"] = effective_capacity(allocation["allocations"], pending)
            for row in rows:
                task_id = row["task_id"]
                row["reserved_slots"] = allocation["allocations"].get(task_id, 0)
                if row["status"] in {"queued", "running", "recovering"}:
                    row["scheduler_state"] = ("admitted" if row["reserved_slots"] else "waiting")
                row["queue_position"] = (list(self.pending).index(task_id) + 1 if task_id in self.pending else None)
                row["pending_simulations"] = pending["by_task"].get(task_id, 0)
                row["expression_queue"] = self._expression_queue(task_id)
            return {"enabled": True, "queue_paused": self.queue_paused, "scheduler": allocation, "platform": pending,
                    "items": sorted(rows, key=lambda row: row["created_at"], reverse=True)}

    def _expression_queue(self, task_id):
        """Read published immutable plan indexes and child evidence; no writes."""
        runs = self._workspace(task_id) / "runs"
        counts = {"published_groups": 0, "published_expressions": 0,
                  "waiting": 0, "submitted": 0, "read_back": 0, "unresolved": 0}
        import hashlib
        for path in runs.rglob("field_research_plan.json"):
            if path.is_symlink():
                continue
            try:
                plan = json.loads(path.read_text(encoding="utf-8"))
                if plan.get("schema_version") != 2:
                    continue
                for entry in plan["groups"]:
                    index = entry["group"]
                    counts["published_groups"] += 1
                    counts["published_expressions"] += entry["size"]
                    batch = path.parent
                    suffix = hashlib.sha256(f"{batch.name}:{index}".encode()).hexdigest()[:8]
                    child = batch / "execution" / f"{batch.name[:-8]}{suffix}"
                    if (child / "simulation_raw.json").is_file():
                        counts["read_back"] += 1
                    elif (child / "execution_failure.json").is_file():
                        counts["unresolved"] += 1
                    elif (child / "simulation_intent.json").is_file():
                        counts["submitted"] += 1
                    else:
                        counts["waiting"] += 1
            except (OSError, ValueError, KeyError, TypeError):
                counts["unresolved"] += 1
        return counts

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
                                    "lifecycle_protocol": PROTOCOL, "status": "queued",
                                    "workflow": workflow, "args": list(command),
                                    "started_at": now(), "updated_at": now()})
        row.update(launch_id=launch_id, active_workflow=workflow, active_args=list(command),
                   status="queued", queued_at=now(), stop_requested=False, local_exit_verified=False)
        row.pop("old_process_may_be_running", None)
        row.pop("runtime_id", None)
        self._save(row)
        self.pending.append(task_id)
        self._dispatch()
        return self._load(task_id)

    def _dispatch(self):
        """Full allocation before child launch; waiting tasks occupy no process."""
        if self.closed or self.queue_paused or self.runtime.closing.is_set():
            return
        global_stop = self.root / "state" / "stop.flag"
        if global_stop.exists() or global_stop.is_symlink():
            return
        while self.pending:
            task_id = self.pending[0]
            row = self._load(task_id)
            if row["status"] != "queued":
                self.pending.popleft()
                continue
            allocations = self.runtime.allocator.snapshot()["allocations"]
            platform = self.runtime.capacity_snapshot()
            if not can_allocate(task_id, row["slots"], allocations, platform):
                # Preserve FIFO for new research. An explicit recovery of
                # occupied orphan slots may bypass a blocked head to avoid a
                # deadlock in which only recovery can release the capacity.
                recovery = None
                for candidate in list(self.pending)[1:]:
                    saved = self._load(candidate)
                    if (platform["by_task"].get(candidate, 0)
                            and saved["status"] == "queued"
                            and saved.get("recovery_requested") is True
                            and can_allocate(candidate, saved["slots"], allocations, platform)):
                        recovery = (candidate, saved)
                        break
                if recovery is None:
                    return
                task_id, row = recovery
            try:
                self.runtime.allocator.acquire(task_id, row["slots"], timeout=0,
                    stopped=lambda: self.runtime.closing.is_set() or self._stop(task_id).exists())
            except SlotAdmissionError:
                return
            try:
                workspace = self._workspace(task_id)
                manifest, _, lease = lifecycle_paths(self._log_dir(workspace), row["launch_id"])
                with SingleWriterLock(lease):
                    launch = json.loads(manifest.read_text(encoding="utf-8"))
                    if launch.get("status") != "queued":
                        raise ValueError("等待任务启动清单不一致")
                    row.update(status="running", runtime_id=self.runtime.runtime_id)
                    self._save(row)
                    atomic_write_json(manifest, {**launch, "status": "running",
                                                 "runtime_id": self.runtime.runtime_id})
                self.pending.remove(task_id)
                thread = Thread(target=self._run, args=(dict(row), list(row["active_args"])),
                                name="research-" + task_id[:8], daemon=True)
                self.threads[task_id] = thread
                thread.start()
            except Exception:
                self.threads.pop(task_id, None)
                self.runtime.allocator.release(task_id)
                if task_id in self.pending:
                    self.pending.remove(task_id)
                row["status"] = "execution_unknown"
                self._save(row)
                raise

    def resume_queue(self):
        with self.lock:
            self.queue_paused = False
            self._dispatch()
            return {"queue_paused": self.queue_paused}

    def close(self):
        with self.lock:
            self.closed = True
            self._wake.set()
        self._scheduler.join()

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
                    self.runtime.retire_task(task_id)
                    self._dispatch()

    def stop(self, task_id):
        with self.lock:
            row = self._refresh(self._load(task_id))
            if row["status"] not in {"queued", "running", "recovering", "execution_unknown"}:
                raise ValueError("任务已退出")
            update_stop_flag(self._stop(task_id), True)
            row["stop_requested"] = True
            if task_id in self.pending:
                self.pending.remove(task_id)
                row["status"] = "cancelled"
                row["local_exit_verified"] = True
            self._save(row)
            self._dispatch()
            return row

    def recover(self, task_id, target, workflow):
        with self.lock:
            row = self._refresh(self._load(task_id))
            if (task_id in self.threads or task_id in self.runtime.allocator.snapshot()["allocations"]
                    or row["status"] not in {"exited", "execution_unknown"}):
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
            row["recovery_requested"] = True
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
