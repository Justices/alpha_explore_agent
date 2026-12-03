"""HTTP adapter for the local Chinese Alpha Workbench."""
from alpha_research.workflows.regular.campaign.repository import CampaignRepository
from alpha_research.state.records import ResearchRecordStore
from http.cookies import CookieError, SimpleCookie
import json
import re
from http.server import BaseHTTPRequestHandler
from pathlib import Path
import subprocess
import sys
from secrets import token_urlsafe
from threading import Lock
from time import monotonic
from urllib.parse import parse_qs, urlsplit

from alpha_research.state.paths import default_state_root, expand_path
from alpha_research.state.writer_lock import WriterLockError
from alpha_research.state.launch_lifecycle import (
    lifecycle_paths, read_receipt,
)

from alpha_research.application.task_configuration import checked_selection, listed_models
from alpha_research.integrations.process.transport import StatusReadError
from workbench.api.requests import (
    read_status, research_arguments, plan_arguments,
)
from workbench.persistence.records import (
    load_workbench_records, save_workbench_records, workbench_revision,
    WorkbenchRecordConflict,
)
from alpha_research.orchestration.tasks.launch_evidence import (
    recent_progress, read_launch_history,
)

WORKBENCH = Path(__file__).resolve().parents[1]
PROJECT = WORKBENCH.parent
COOKIE_NAME = "alpha_workbench_session"
SESSION_SECONDS = 86400


from workbench.application.launches import WorkbenchLaunchService
from workbench.application.actions import research_action

def handler_for(agent_args, port, *, credentials_from_config=False, runtime_transport=None, monotonic_fn=None):
    monotonic_fn = monotonic if monotonic_fn is None else monotonic_fn
    origin = f"http://127.0.0.1:{port}"
    session_lock = Lock()
    sessions = {}
    root = (expand_path(agent_args[agent_args.index("--state-root") + 1]).resolve()
            if "--state-root" in agent_args else default_state_root())
    log_dir = root / "state" / "logs" / "workbench"
    parallel = None
    catalog = None
    parallel_runtime = runtime_transport.account if runtime_transport is not None else None
    if parallel_runtime is not None:
        from alpha_research.application.task_composition import build_task_application
        from workbench.platform.catalog import PlatformCatalog
        parallel = build_task_application(root, agent_args, parallel_runtime, PROJECT)
        parallel.supervisor.open()
        from alpha_research.application.task_control import TaskControlEndpoint
        runtime_transport.attach_task_control(TaskControlEndpoint(parallel))
        catalog = PlatformCatalog(parallel_runtime)
        try:
            catalog.settings()
        except (OSError, RuntimeError, ValueError, KeyError, TypeError):
            print("平台设置预加载失败，可在工作台手动重试", file=sys.stderr)
    launches = WorkbenchLaunchService(root, agent_args)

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
                if not local_control and credentials_from_config and not launches.configured_credentials_available():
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
                    with parallel.supervisor.lock:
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
                        result = parallel.supervisor.resume_queue()
                    elif action == "stop" and set(request) == {"action", "task_id"}:
                        result = parallel.stop(task_id)
                    elif action == "recover" and set(request) == {"action", "task_id", "workflow", "target"}:
                        result = parallel.resume(task_id, request["target"], request["workflow"])
                    else:
                        raise ValueError("并行任务操作无效")
                    self.respond_json(202, result)
                    return
                if self.path == "/api/research":
                    if parallel is not None:
                        self.respond_json(409, {"error": "并行模式请使用独立任务面板进行恢复和停止"})
                        return
                    self.respond_json(*research_action(launches, request, credentials))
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
            with launches.launch_lock:
                launches.refresh_restored_launch()
                if launches.launch["status"] in {"running", "execution_unknown"}:
                    code, payload = 409, {"error": (
                        launches.launch.get("recovery_message") if launches.launch["status"] == "execution_unknown"
                        else "已有研究任务正在运行")}
                else:
                    code, payload = launches.start_workflow(
                        args, credentials, selection,
                        workflow=f"{workflow}_plan" if self.path == "/api/plan" else workflow,
                        primary_id=primary_id)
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
                        from alpha_research.orchestration.tasks.capacity import effective_capacity
                        allocation = parallel_runtime.allocator.snapshot()
                        platform = parallel_runtime.capacity_snapshot()
                        result = {"limit": allocation["limit"], "reserved": allocation["reserved"],
                                  "allocations": allocation["allocations"], "pending": platform["pending"],
                                  "available": effective_capacity(allocation["allocations"], platform),
                                  "queue_paused": parallel.supervisor.queue_snapshot()["paused"], "waiting": len(parallel.supervisor.queue_snapshot()["waiting"])}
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
                    result = parallel.query(task_id) if action == "status" else {"events": parallel.events(task_id)}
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
                with launches.launch_lock:
                    launches.refresh_restored_launch()
                    payload = dict(launches.launch)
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
                    "configured": (launches.configured_credentials_available() if credentials_from_config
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
                    path, _ = CampaignRepository(root, ResearchRecordStore(root)).load(target)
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
