"""HTTP adapter for the local Chinese Alpha Workbench."""
import hashlib
from datetime import datetime, timezone
import math
from http.cookies import CookieError, SimpleCookie
import json
import os
import re
from http.server import BaseHTTPRequestHandler
from pathlib import Path
import subprocess
import sys
from secrets import token_urlsafe
from threading import Lock, Thread
from time import monotonic
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from alpha_research.progress import PROGRESS_ENV, write_progress
from alpha_research.orchestration.recovery import RecoveryCoordinator, RecoveryError
from alpha_research.state.paths import default_state_root, expand_path
from alpha_research.state.operation_lock import SubmissionGateError
from alpha_research.state.store import atomic_write_json, update_stop_flag
from alpha_research.state.writer_lock import SingleWriterLock, WriterLockError
from alpha_research.state.launch_lifecycle import (
    LAUNCH_ID_ENV, LAUNCH_ROOT_ENV, PROTOCOL, lifecycle_paths, read_receipt,
    project_outcome,
)
from alpha_research.workflows.regular.campaign import (
    campaign_can_resume, delete_saved_campaign, load_saved_campaign,
)
from workbench.platform.models import checked_selection, initialize_research_config, listed_models
from workbench.platform.recovery import inspect_local_platform_evidence
from workbench.process.child import agent_command, agent_env, read_agent_status, StatusReadError
from workbench.tasks.manager import ResearchTaskManager
from workbench.platform.catalog import PlatformCatalog
from workbench.api.requests import (
    read_status, campaign_arguments, research_arguments, plan_arguments,
)
from workbench.persistence.records import (
    load_workbench_records, save_workbench_records, workbench_revision,
    WorkbenchRecordConflict, _validate_workbench_records,
)
from workbench.persistence.launches import (
    recent_progress, launch_manifest_path, write_launch_manifest,
    read_launch_history, persist_outcome_links, inspect_child_lifecycle,
    restore_launch_state, recovery_intent_path,
)

WORKBENCH = Path(__file__).resolve().parents[1]
PROJECT = WORKBENCH.parent
COOKIE_NAME = "alpha_workbench_session"
SESSION_SECONDS = 86400


def handler_for(agent_args, port, *, credentials_from_config=False, parallel_runtime=None, monotonic_fn=monotonic):
    origin = f"http://127.0.0.1:{port}"
    launch_lock = Lock()
    session_lock = Lock()
    sessions = {}
    root = (expand_path(agent_args[agent_args.index("--state-root") + 1]).resolve()
            if "--state-root" in agent_args else default_state_root())
    log_dir = root / "state" / "logs" / "workbench"
    parallel = None
    catalog = None
    if parallel_runtime is not None:
        from workbench.tasks.manager import ResearchTaskManager
        from workbench.platform.catalog import PlatformCatalog
        parallel = ResearchTaskManager(root, agent_args, parallel_runtime, PROJECT)
        catalog = PlatformCatalog(parallel_runtime)
        try:
            catalog.settings()
        except (OSError, RuntimeError, ValueError, KeyError, TypeError):
            print("平台设置预加载失败，可在工作台手动重试", file=sys.stderr)
    launch = restore_launch_state(log_dir)
    restored_launch = True

    def refresh_restored_launch():
        if restored_launch and launch.get("status") in {"running", "execution_unknown"}:
            updated = restore_launch_state(log_dir)
            launch.clear()
            launch.update(updated)

    def configured_credentials_available():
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

    def launch_stop_flag(launch_id):
        return root / "state" / f"workbench-{launch_id}.stop"

    def run_workflow(args, credentials, log_path, selection, workflow="regular"):
        nonlocal restored_launch
        outcome = {"status": "failed", "workflow": workflow}
        stop_flag = launch_stop_flag(log_path.stem)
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
                agent_command(agent_args, command),
                cwd=PROJECT, env={**agent_env(), PROGRESS_ENV: str(log_path),
                                  "ALPHA_RESEARCH_LAUNCH_STOP": str(stop_flag),
                                  LAUNCH_ID_ENV: log_path.stem, LAUNCH_ROOT_ENV: str(root)},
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
            outcome = project_outcome(result.returncode, result.stdout, workflow, root)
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
            with launch_lock:
                finished_at = datetime.now(timezone.utc).isoformat()
                try:
                    manifest = launch_manifest_path(log_dir, log_path.stem)
                    saved = json.loads(manifest.read_text(encoding="utf-8"))
                    _, receipt, _ = lifecycle_paths(log_dir, log_path.stem)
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
                    persist_outcome_links(log_dir, log_path.stem, saved)
                    # Persist the terminal state before releasing the launch slot.
                    write_launch_manifest(log_dir, log_path.stem, saved)
                except (OSError, ValueError, TypeError, AttributeError):
                    restored_launch = True
                    launch.update(status="execution_unknown", execution_unknown=True,
                                  recovery_required=True, manifest_persist_failed=True,
                                  updated_at=finished_at,
                                  recovery_message="研究进程结果无法持久化；请核对原始证据和旧进程后人工确认。")
                else:
                    launch.update(outcome, updated_at=finished_at, finished_at=finished_at)
                    if outcome["status"] == "execution_unknown":
                        restored_launch = True
                    else:
                        try:
                            stop_flag.unlink(missing_ok=True)
                        except OSError:
                            launch["stop_flag_cleanup_pending"] = True
                try:
                    if launch["status"] == "execution_unknown":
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

    def start_workflow(args, credentials, selection, campaign_id=None,
                       workflow="regular", primary_id=None):
        nonlocal restored_launch
        if launch.get("status") == "execution_unknown":
            return 409, {"error": launch.get("recovery_message",
                "旧任务执行状态未知；请先确认旧 Agent 子进程已退出。")}
        restored_launch = False
        launch.clear()
        launch_id = uuid4().hex
        started_at = datetime.now(timezone.utc).isoformat()
        launch.update(status="running", launch_id=launch_id, workflow=workflow,
                      started_at=started_at, updated_at=started_at)
        if selection:
            launch.update(lead=selection["lead"], executor=selection["executor"])
        if campaign_id:
            launch["campaign_id"] = campaign_id
        if primary_id:
            launch["primary_id"] = primary_id
        log_path = log_dir / f"{launch['launch_id']}.jsonl"
        try:
            log_dir.mkdir(parents=True, exist_ok=True)
            log_path.touch(exist_ok=False)
            write_launch_manifest(log_dir, launch_id, {
                "args": args, "models": selection, "workflow": workflow,
                "primary_id": primary_id, "campaign_id": campaign_id, "status": "running",
                "lifecycle_protocol": PROTOCOL,
                "started_at": started_at, "updated_at": started_at,
            })
            Thread(target=run_workflow,
                   args=(args, credentials, log_path, selection, workflow),
                   daemon=True).start()
        except (OSError, RuntimeError, ValueError):
            launch["status"] = "failed"
            launch["updated_at"] = datetime.now(timezone.utc).isoformat()
            try:
                write_launch_manifest(log_dir, launch_id, {
                    **launch, "args": args, "models": selection,
                    "primary_id": primary_id, "finished_at": launch["updated_at"],
                })
            except (OSError, ValueError):
                launch.update(status="execution_unknown", recovery_required=True,
                              recovery_message="启动失败且清单无法保存，请核对旧任务。")
                restored_launch = True
            return 503, {"error": "无法启动研究进程"}
        return 202, dict(launch)

    class Handler(BaseHTTPRequestHandler):
        def respond(self, code, content_type, body, cookie=None, etag=None):
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            if cookie:
                self.send_header("Set-Cookie", cookie)
            if etag:
                self.send_header("ETag", etag)
            self.end_headers()
            self.wfile.write(body)

        def respond_json(self, code, payload, cookie=None, etag=None):
            self.respond(code, "application/json; charset=utf-8",
                         json.dumps(payload, ensure_ascii=False).encode("utf-8"), cookie, etag)

        def session_id(self):
            try:
                value = SimpleCookie(self.headers.get("Cookie", "")).get(COOKIE_NAME)
            except CookieError:
                return None
            return value.value if value else None

        def browser_credentials(self):
            with session_lock:
                now = monotonic_fn()
                for token in [key for key, (expires, _) in sessions.items() if expires <= now]:
                    del sessions[token]
                entry = sessions.get(self.session_id())
                return entry[1] if entry else None

        def save_credentials(self, request):
            if (not isinstance(request, dict) or set(request) != {"username", "password"}
                    or not all(isinstance(value, str) and value.strip()
                               for value in request.values())):
                raise ValueError("请输入 BRAIN 用户名和密码")
            token = token_urlsafe(32)
            with session_lock:
                sessions.pop(self.session_id(), None)
                sessions[token] = (monotonic_fn() + SESSION_SECONDS, request)
            cookie = (f"{COOKIE_NAME}={token}; Max-Age={SESSION_SECONDS}; "
                      "Path=/api; HttpOnly; SameSite=Strict")
            self.respond_json(200, {"configured": True}, cookie)

        def do_POST(self):
            if (self.headers.get("Host") != f"127.0.0.1:{port}"
                    or self.headers.get("Origin") != origin):
                self.respond_json(403, {"error": "请通过本机工作台启动研究"})
                return
            if self.path not in {
                    "/api/launch", "/api/credentials", "/api/research",
                    "/api/workbench-records", "/api/plan", "/api/tasks", "/api/catalog/pull"}:
                self.send_error(404)
                return
            if self.headers.get_content_type() != "application/json":
                self.respond_json(415, {"error": "请求必须使用 JSON"})
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                maximum = 5 * 1024 * 1024 if self.path == "/api/workbench-records" else 16384
                if not 0 < length <= maximum:
                    raise ValueError("请求大小无效")
                self.connection.settimeout(5)
                request = json.loads(self.rfile.read(length))
                if self.path == "/api/credentials":
                    if credentials_from_config:
                        self.respond_json(409, {"error": "当前使用配置文件凭证，禁止网页覆盖"})
                        return
                    self.browser_credentials()  # Remove expired entries before storing credentials.
                    self.save_credentials(request)
                    return
                if self.path == "/api/workbench-records":
                    revision = self.headers.get("If-Match", "")
                    if not re.fullmatch(r'"[0-9a-f]{64}"', revision):
                        self.respond_json(428, {"error": "保存前必须读取最新工作台记录"})
                        return
                    try:
                        saved = save_workbench_records(root, request, expected_revision=revision)
                    except WorkbenchRecordConflict as exc:
                        self.respond_json(412, {"error": str(exc)})
                    except WriterLockError:
                        self.respond_json(409, {"error": "工作台记录正在被另一个进程保存，请重试"})
                    else:
                        self.respond_json(200, saved, etag=workbench_revision(request))
                    return
                credentials = None if credentials_from_config else self.browser_credentials()
                local_control = (isinstance(request, dict) and
                                 ((self.path == "/api/research" and request.get("action") in ("stop", "acknowledge-interrupted"))
                                  or (self.path == "/api/tasks" and request.get("action") == "stop")))
                if not local_control and credentials_from_config and not configured_credentials_available():
                    self.respond_json(401, {"error": "请在启动环境配置 BRAIN_CREDENTIALS_FILE"})
                    return
                if not local_control and not credentials_from_config and credentials is None:
                    self.respond_json(401, {"error": "请先设置 BRAIN 凭证，凭证有效期为 24 小时"})
                    return
                if self.path == "/api/catalog/pull":
                    if catalog is None or not isinstance(request, dict):
                        raise ValueError("共享目录服务未启用")
                    kind = request.get("kind")
                    expected = {"kind"} if kind == "operators" else {"kind", "region", "delay", "universe"}
                    if kind == "fields":
                        expected.add("dataset_ids")
                    if kind not in {"datasets", "fields", "operators"} or set(request) != expected:
                        raise ValueError("目录拉取参数无效")
                    # Canonical snapshot paths are referenced by running cases.
                    # Do not replace them while any managed reservation is held.
                    with parallel.lock:
                        if parallel_runtime.allocator.snapshot()["reserved"]:
                            self.respond_json(409, {"error": "存在运行中研究，暂不能刷新研究快照"})
                            return
                        try:
                            if kind == "operators":
                                result = catalog.pull_operators()
                            elif kind == "fields":
                                result = catalog.pull_fields(request["region"], request["delay"],
                                    request["universe"], request["dataset_ids"])
                            else:
                                result = catalog.datasets(request["region"], request["delay"],
                                    request["universe"], refresh=True)
                        except (OSError, RuntimeError, KeyError, TypeError):
                            self.respond_json(503, {"error": "目录拉取失败；已有效的文件不会被失败请求覆盖"})
                            return
                    self.respond_json(200, result)
                    return
                if self.path == "/api/tasks":
                    if parallel is None or not isinstance(request, dict):
                        raise ValueError("并行任务模式未启用")
                    action, task_id = request.get("action"), request.get("task_id")
                    if action == "resume-queue" and set(request) == {"action"}:
                        result = parallel.resume_queue()
                    elif action == "stop" and set(request) == {"action", "task_id"}:
                        result = parallel.stop(task_id)
                    elif action == "recover" and set(request) == {"action", "task_id", "workflow", "target"}:
                        result = parallel.recover(task_id, request["target"], request["workflow"])
                    else:
                        raise ValueError("并行任务操作无效")
                    self.respond_json(202, result)
                    return
                if self.path == "/api/research":
                    if parallel is not None:
                        self.respond_json(409, {"error": "并行模式请使用独立任务面板进行恢复和停止"})
                        return
                    self.research_action(request, credentials)
                    return
                if not isinstance(request, dict):
                    raise ValueError("研究启动请求必须是 JSON 对象")
                if self.path == "/api/plan":
                    workflow, args, primary_id = plan_arguments(request)
                    selection = None
                else:
                    selection = checked_selection(
                        {key: request.get(key) for key in ("lead", "executor")},
                        agent_args, root)
                    workflow, args, primary_id = research_arguments({
                        key: value for key, value in request.items()
                        if key not in ("lead", "executor")})
            except (OSError, UnicodeError, json.JSONDecodeError):
                self.respond_json(400, {"error": "无法读取请求"})
                return
            except ValueError as exc:
                self.respond_json(400, {"error": str(exc)})
                return
            if parallel is not None:
                try:
                    catalog.validate_request(workflow, request)
                except ValueError as exc:
                    self.respond_json(400, {"error": str(exc)})
                    return
                except (OSError, RuntimeError, KeyError, TypeError):
                    self.respond_json(503, {"error": "无法核实平台研究范围，请重新加载目录"})
                    return
                try:
                    slots = request.get("simulation_slots", 8) if workflow == "regular" and self.path == "/api/launch" else 1
                    result = parallel.start(f"{workflow}_plan" if self.path == "/api/plan" else workflow, args, selection, slots)
                    self.respond_json(202, {**result, "task_status": result["status"], "status": "idle", "parallel": True})
                except (OSError, ValueError, RuntimeError) as exc:
                    self.respond_json(409, {"error": "无法创建隔离研究任务：" + type(exc).__name__})
                return
            with launch_lock:
                refresh_restored_launch()
                if launch["status"] in {"running", "execution_unknown"}:
                    code, payload = 409, {"error": (
                        launch.get("recovery_message") if launch["status"] == "execution_unknown"
                        else "已有研究任务正在运行")}
                else:
                    code, payload = start_workflow(
                        args, credentials, selection,
                        workflow=f"{workflow}_plan" if self.path == "/api/plan" else workflow,
                        primary_id=primary_id)
            self.respond_json(code, payload)

        def research_action(self, request, credentials):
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
                with launch_lock:
                    refresh_restored_launch()
                    if launch["status"] in {"running", "execution_unknown"}:
                        code, payload = 409, {"error": launch.get("recovery_message") or "请等待当前任务结束"}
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
                                code, payload = start_workflow(
                                    ["recover-workflow", f"--workflow={workflow}", str(target_path)],
                                    credentials, None, workflow=f"{workflow}_recovery",
                                    primary_id=str(target_path))
                self.respond_json(code, payload)
                return

            if action == "resume":
                if set(request) != {"action", "id", "lead", "executor"}:
                    raise ValueError("恢复 Campaign 必须明确选择 Lead 与 Executor")
            elif action in {"stop", "delete", "acknowledge-interrupted"}:
                if set(request) != {"action", "id"}:
                    raise ValueError("研究操作参数无效")
            else:
                raise ValueError("研究操作无效")

            with launch_lock:
                refresh_restored_launch()
                running = launch["status"] == "running"
                if action == "acknowledge-interrupted":
                    if launch.get("status") != "execution_unknown" or target != launch.get("launch_id"):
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
                            launch.clear()
                            launch.update(restored)
                            code, payload = 200, dict(launch)
                elif action == "stop":
                    if (launch["status"] not in {"running", "execution_unknown"}
                            or target != launch.get("launch_id")):
                        code, payload = 409, {"error": "本次网页启动已结束或已切换"}
                    elif str(launch.get("workflow", "")).endswith(("_recovery", "_plan")):
                        code, payload = 409, {"error": "只读核对任务不可中断"}
                    else:
                        try:
                            update_stop_flag(launch_stop_flag(target), True)
                        except (OSError, SubmissionGateError):
                            code, payload = 503, {"error": "未能设置终止标记，请重试"}
                        else:
                            stopped_at = datetime.now(timezone.utc).isoformat()
                            launch["stop_requested"] = True
                            launch["stop_requested_at"] = stopped_at
                            launch["updated_at"] = stopped_at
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
                            code, payload = 202, dict(launch)
                elif launch.get("status") == "execution_unknown":
                    code, payload = 409, {"error": launch.get("recovery_message",
                        "旧任务执行状态未知；请先确认旧 Agent 子进程已退出。")}
                elif running:
                    code, payload = 409, {"error": "请等待当前任务结束"}
                elif action == "resume":
                    _, saved = load_saved_campaign(root, target)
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
                        code, payload = start_workflow(
                            ["run-campaign", f"--resume-campaign={target}"],
                            credentials, selected, target, workflow="regular")
                else:
                    try:
                        with SingleWriterLock(root / "state" / "agent.lock"):
                            delete_saved_campaign(root, target)
                            (log_dir / (target + ".models.json")).unlink(missing_ok=True)
                    except (OSError, WriterLockError):
                        code, payload = 409, {"error": "研究状态正在使用或无法保存"}
                    else:
                        if launch.get("campaign_id") == target:
                            launch.clear()
                            launch["status"] = "idle"
                        code, payload = 200, {"deleted": target}
            self.respond_json(code, payload)

        def do_GET(self):
            if self.headers.get("Host") != f"127.0.0.1:{port}":
                self.send_error(403)
                return
            if self.path == "/":
                self.respond(200, "text/html; charset=utf-8",
                             (WORKBENCH / "AlphaResearchWorkbench.html").read_bytes())
                return
            url = urlsplit(self.path)
            if url.path in {"/api/catalog/settings", "/api/catalog/datasets", "/api/slots"}:
                if catalog is None:
                    self.respond_json(409, {"error": "请使用 --credentials-from-config --parallel 启动共享 Runtime"})
                    return
                try:
                    query = parse_qs(url.query, keep_blank_values=True, strict_parsing=True)
                    allowed = ({"refresh"} if url.path == "/api/catalog/settings" else
                               {"region", "delay", "universe", "category"}
                               if url.path == "/api/catalog/datasets" else set())
                    if set(query) - allowed or any(len(values) != 1 for values in query.values()):
                        raise ValueError("目录查询参数无效")
                    params = {key: values[0] for key, values in query.items()}
                    refresh = params.pop("refresh", "0")
                    if refresh not in {"0", "1"}:
                        raise ValueError("刷新参数无效")
                    if url.path == "/api/catalog/settings":
                        result = catalog.settings(refresh == "1")
                    elif url.path == "/api/catalog/datasets":
                        result = catalog.datasets(params.get("region"), int(params.get("delay", "1")),
                                                  params.get("universe") or None,
                                                  params.get("category") or None)
                    else:
                        from alpha_research.integrations.brain.scheduler import effective_capacity
                        allocation = parallel_runtime.allocator.snapshot()
                        platform = parallel_runtime.capacity_snapshot()
                        result = {"limit": allocation["limit"], "reserved": allocation["reserved"],
                                  "allocations": allocation["allocations"], "pending": platform["pending"],
                                  "available": effective_capacity(allocation["allocations"], platform),
                                  "queue_paused": parallel.queue_paused, "waiting": len(parallel.pending)}
                    self.respond_json(200, result)
                except ValueError as exc:
                    self.respond_json(400, {"error": str(exc)})
                except (OSError, RuntimeError, KeyError, TypeError):
                    self.respond_json(503, {"error": "BRAIN 平台目录或槽位状态暂不可读取，请重试"})
                return
            if self.path == "/api/tasks":
                try:
                    self.respond_json(200, parallel.snapshot() if parallel is not None else {"enabled": False})
                except (OSError, ValueError, RuntimeError):
                    self.respond_json(503, {"error": "任务状态不可读取"})
                return
            if self.path.startswith("/api/tasks/"):
                try:
                    _, _, _, task_id, action = self.path.split("/")
                    if parallel is None or action not in {"status", "events"}:
                        raise ValueError("任务接口不可用")
                    result = parallel.status(task_id) if action == "status" else {"events": parallel.events(task_id)}
                    self.respond_json(200, result)
                except StatusReadError as exc:
                    self.respond_json(503, {"error": str(exc)})
                except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
                    self.respond_json(404, {"error": "任务记录不可读取"})
                return
            if self.path == "/api/launch":
                if parallel is not None:
                    self.respond_json(200, {"status": "idle", "parallel": True})
                    return
                with launch_lock:
                    refresh_restored_launch()
                    payload = dict(launch)
                if "launch_id" in payload:
                    if payload.get("status") == "running":
                        try:
                            _, receipt, _ = lifecycle_paths(log_dir, payload["launch_id"])
                            child = read_receipt(receipt, payload["launch_id"])
                            if child:
                                payload.update(child_pid=child["pid"], child_started_at=child["started_at"])
                        except (OSError, ValueError, KeyError):
                            pass
                    payload["events"] = recent_progress(log_dir / f"{payload['launch_id']}.jsonl")
                self.respond_json(200, payload)
                return
            if self.path == "/api/launches":
                self.respond_json(200, {"items": read_launch_history(log_dir, limit=50)})
                return
            if self.path == "/api/credentials":
                self.respond_json(200, {
                    "configured": (configured_credentials_available() if credentials_from_config
                                   else self.browser_credentials() is not None),
                    "source": "config_file" if credentials_from_config else "browser_session",
                    "authentication_verified": False})
                return
            if self.path == "/api/models":
                try:
                    self.respond_json(200, listed_models(agent_args, root))
                except (OSError, ValueError):
                    self.respond_json(503, {"error": "模型注册中心不可用"})
                return
            if self.path == "/api/workbench-records":
                try:
                    payload = load_workbench_records(root)
                    self.respond_json(200, payload, etag=workbench_revision(payload))
                except (OSError, ValueError):
                    self.respond_json(503, {"error": "项目工作台记录不可读取"})
                return
            url = urlsplit(self.path)
            if url.path == "/api/research-summary":
                target = parse_qs(url.query).get("id", [""])[0]
                try:
                    path, _ = load_saved_campaign(root, target)
                    report = json.loads(path.with_name(f"{target}_summary.json").read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    self.respond_json(404, {"error": "没有可读取的研究复盘"})
                else:
                    self.respond_json(200, report)
                return
            if self.path != "/api/status":
                self.send_error(404)
                return
            try:
                payload = json.dumps(read_status(agent_args), ensure_ascii=False).encode("utf-8")
            except StatusReadError as exc:
                self.respond_json(503, {"error": str(exc)})
                return
            except (OSError, ValueError, subprocess.SubprocessError):
                self.respond_json(503, {"error": "Agent status unavailable"})
                return
            self.respond(200, "application/json; charset=utf-8", payload)

    Handler.parallel_manager = parallel
    return Handler
