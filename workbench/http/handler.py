"""HTTP adapter for the local Chinese Alpha Workbench."""

from http.cookies import CookieError, SimpleCookie
import json
import re
from http.server import BaseHTTPRequestHandler
from pathlib import Path
import subprocess
from secrets import token_urlsafe
from threading import Lock
from time import monotonic
from urllib.parse import parse_qs, urlsplit

from alpha_research.state.paths import default_state_root, expand_path
from alpha_research.state.writer_lock import WriterLockError

from alpha_research.application.task_configuration import (
    listed_models,
    research_config_path,
)
from workbench.persistence.records import (
    load_workbench_records,
    save_workbench_records,
    workbench_revision,
    WorkbenchRecordConflict,
)

WORKBENCH = Path(__file__).resolve().parents[1]
PROJECT = WORKBENCH.parent
COOKIE_NAME = "alpha_workbench_session"
SESSION_SECONDS = 86400


from workbench.application.workspace import WorkbenchWorkspace
from workbench.application.commands import WorkbenchCommands


def handler_for(
    agent_args,
    port,
    *,
    credentials_from_config=False,
    runtime_transport=None,
    monotonic_fn=None,
):
    monotonic_fn = monotonic if monotonic_fn is None else monotonic_fn
    origin = f"http://127.0.0.1:{port}"
    session_lock = Lock()
    sessions = {}
    root = (
        expand_path(agent_args[agent_args.index("--state-root") + 1]).resolve()
        if "--state-root" in agent_args
        else default_state_root()
    )
    workspace = WorkbenchWorkspace(
        root=root, arguments=agent_args, project=PROJECT, transport=runtime_transport
    )
    if runtime_transport is not None:
        workspace.open()
    commands = WorkbenchCommands(workspace)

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
            self.respond(
                code,
                "application/json; charset=utf-8",
                json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                cookie,
                etag,
            )

        def session_id(self):
            try:
                value = SimpleCookie(self.headers.get("Cookie", "")).get(COOKIE_NAME)
            except CookieError:
                return None
            return value.value if value else None

        def browser_credentials(self):
            with session_lock:
                now = monotonic_fn()
                for token in [
                    key for key, (expires, _) in sessions.items() if expires <= now
                ]:
                    del sessions[token]
                entry = sessions.get(self.session_id())
                return entry[1] if entry else None

        def save_credentials(self, request):
            if (
                not isinstance(request, dict)
                or set(request) != {"username", "password"}
                or not all(
                    isinstance(value, str) and value.strip()
                    for value in request.values()
                )
            ):
                raise ValueError("请输入 BRAIN 用户名和密码")
            workspace.replace_credentials(request)
            workspace.open(request)
            token = token_urlsafe(32)
            with session_lock:
                sessions.pop(self.session_id(), None)
                sessions[token] = (monotonic_fn() + SESSION_SECONDS, request)
            cookie = (
                f"{COOKIE_NAME}={token}; Max-Age={SESSION_SECONDS}; "
                "Path=/api; HttpOnly; SameSite=Strict"
            )
            self.respond_json(200, {"configured": True}, cookie)

        def do_POST(self):
            if (
                self.headers.get("Host") != f"127.0.0.1:{port}"
                or self.headers.get("Origin") != origin
            ):
                self.respond_json(403, {"error": "请通过本机工作台启动研究"})
                return
            if self.path not in {
                "/api/launch",
                "/api/credentials",
                "/api/research",
                "/api/workbench-records",
                "/api/plan",
                "/api/tasks",
                "/api/catalog/pull",
            }:
                self.send_error(404)
                return
            if self.headers.get_content_type() != "application/json":
                self.respond_json(415, {"error": "请求必须使用 JSON"})
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                maximum = (
                    5 * 1024 * 1024 if self.path == "/api/workbench-records" else 16384
                )
                if not 0 < length <= maximum:
                    raise ValueError("请求大小无效")
                self.connection.settimeout(5)
                request = json.loads(self.rfile.read(length))
                if self.path == "/api/credentials":
                    if credentials_from_config:
                        self.respond_json(
                            409, {"error": "当前使用配置文件凭证，禁止网页覆盖"}
                        )
                        return
                    self.browser_credentials()  # Remove expired entries before storing credentials.
                    self.save_credentials(request)
                    return
                if self.path == "/api/workbench-records":
                    revision = self.headers.get("If-Match", "")
                    if not re.fullmatch(r'"[0-9a-f]{64}"', revision):
                        self.respond_json(
                            428, {"error": "保存前必须读取最新工作台记录"}
                        )
                        return
                    try:
                        saved = save_workbench_records(
                            root, request, expected_revision=revision
                        )
                    except WorkbenchRecordConflict as exc:
                        self.respond_json(412, {"error": str(exc)})
                    except WriterLockError:
                        self.respond_json(
                            409, {"error": "工作台记录正在被另一个进程保存，请重试"}
                        )
                    else:
                        self.respond_json(200, saved, etag=workbench_revision(request))
                    return
                credentials = (
                    None if credentials_from_config else self.browser_credentials()
                )
                local_control = isinstance(request, dict) and (
                    (self.path == "/api/research" and request.get("action") in ("stop", "delete"))
                    or (self.path == "/api/tasks" and request.get("action") == "stop")
                )
                if (
                    not local_control
                    and credentials_from_config
                    and not workspace.configured_credentials_available()
                ):
                    self.respond_json(
                        401, {"error": "请在启动环境配置 BRAIN_CREDENTIALS_FILE"}
                    )
                    return
                if (
                    not local_control
                    and not credentials_from_config
                    and credentials is None
                ):
                    self.respond_json(
                        401, {"error": "请先设置 BRAIN 凭证，凭证有效期为 24 小时"}
                    )
                    return
                self.respond_json(*commands.execute(self.path, request, credentials))
            except WriterLockError:
                self.respond_json(
                    409, {"error": "研究工作区正在使用，请等待当前操作结束"}
                )
            except (UnicodeError, json.JSONDecodeError):
                self.respond_json(400, {"error": "无法读取请求"})
            except ValueError as exc:
                self.respond_json(400, {"error": str(exc)})
            except (OSError, RuntimeError, KeyError, TypeError):
                self.respond_json(
                    503, {"error": ("本地文件尚未清理完成，请关闭占用文件后重试删除"
                                   if self.path == "/api/research" and isinstance(request, dict)
                                   and request.get("action") == "delete"
                                   else "无法完成研究操作，请核对任务记录和平台连接")}
                )

        def do_GET(self):
            if self.headers.get("Host") != f"127.0.0.1:{port}":
                self.send_error(403)
                return
            if self.path == "/":
                self.respond(
                    200,
                    "text/html; charset=utf-8",
                    (WORKBENCH / "AlphaResearchWorkbench.html").read_bytes(),
                )
                return
            url = urlsplit(self.path)
            if url.path == "/api/evaluations":
                try:
                    query = parse_qs(url.query, keep_blank_values=True, strict_parsing=True)
                    allowed = {"kind", "page", "page_size", "sort", "direction"}
                    if set(query) - allowed or any(len(values) != 1 for values in query.values()):
                        raise ValueError("审核查询参数无效")
                    params = {key: values[0] for key, values in query.items()}
                    if "kind" not in params:
                        raise ValueError("缺少审核列表类型")
                    for key in ("page", "page_size"):
                        if key in params:
                            params[key] = int(params[key])
                    with workspace.read_queries() as queries:
                        report = queries.evaluation_history(**params)
                except ValueError:
                    self.respond_json(400, {"error": "审核查询参数无效"})
                except (OSError, TypeError, KeyError):
                    self.respond_json(503, {"error": "审核记录暂不可读取"})
                else:
                    self.respond_json(200, report)
                return
            if url.path in {
                "/api/catalog/settings",
                "/api/catalog/datasets",
                "/api/slots",
            }:
                try:
                    query = parse_qs(
                        url.query, keep_blank_values=True, strict_parsing=True
                    )
                    allowed = (
                        {"refresh"}
                        if url.path == "/api/catalog/settings"
                        else {"region", "delay", "universe", "category"}
                        if url.path == "/api/catalog/datasets"
                        else set()
                    )
                    if set(query) - allowed or any(
                        len(values) != 1 for values in query.values()
                    ):
                        raise ValueError("目录查询参数无效")
                    params = {key: values[0] for key, values in query.items()}
                    refresh = params.pop("refresh", "0")
                    if refresh not in {"0", "1"}:
                        raise ValueError("刷新参数无效")
                    if url.path == "/api/slots":
                        snapshot = workspace.snapshot()
                        allocation, platform = (
                            snapshot["scheduler"],
                            snapshot["platform"],
                        )
                        result = {
                            "limit": allocation["limit"],
                            "reserved": allocation["reserved"],
                            "allocations": allocation["allocations"],
                            "pending": platform["pending"],
                            "available": allocation["effective_available"],
                            "queue_paused": snapshot["queue_paused"],
                            "waiting": sum(
                                row["status"] == "queued" for row in snapshot["items"]
                            ),
                        }
                    else:
                        credentials = (
                            None
                            if credentials_from_config
                            else self.browser_credentials()
                        )
                        if (
                            credentials_from_config
                            and not workspace.configured_credentials_available()
                            or not credentials_from_config
                            and credentials is None
                        ):
                            self.respond_json(401, {"error": "请先设置 BRAIN 凭证"})
                            return
                        if workspace.catalog is None:
                            self.respond_json(
                                409,
                                {"error": "平台连接尚未打开，请重新保存凭证或启动服务"},
                            )
                            return
                        catalog = workspace.catalog
                        if url.path == "/api/catalog/settings":
                            result = catalog.settings(refresh == "1")
                        else:
                            result = catalog.datasets(
                                params.get("region"),
                                int(params.get("delay", "1")),
                                params.get("universe") or None,
                                params.get("category") or None,
                            )
                    self.respond_json(200, result)
                except ValueError as exc:
                    self.respond_json(400, {"error": str(exc)})
                except (OSError, RuntimeError, KeyError, TypeError):
                    self.respond_json(
                        503, {"error": "BRAIN 平台目录或槽位状态暂不可读取，请重试"}
                    )
                return
            if self.path == "/api/tasks":
                try:
                    self.respond_json(200, workspace.snapshot())
                except (OSError, ValueError, RuntimeError):
                    self.respond_json(503, {"error": "任务状态不可读取"})
                return
            if self.path.startswith("/api/tasks/"):
                try:
                    _, _, _, task_id, action = self.path.split("/")
                    if action not in {"status", "events"}:
                        raise ValueError("任务接口不可用")
                    with workspace.read_queries() as queries:
                        result = (
                            queries.task(task_id)
                            if action == "status"
                            else {"events": queries.events(task_id)}
                        )
                    self.respond_json(200, result)
                except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
                    self.respond_json(404, {"error": "任务记录不可读取"})
                return
            if self.path in {"/api/launch", "/api/launches"}:
                try:
                    with workspace.read_queries() as queries:
                        history = queries.launches(active=workspace.queue()["active"])
                    self.respond_json(
                        200,
                        {"items": history}
                        if self.path == "/api/launches"
                        else history[0]
                        if history
                        else {"status": "idle"},
                    )
                except (OSError, ValueError, KeyError, TypeError):
                    self.respond_json(503, {"error": "任务启动记录不可读取"})
                return
            if self.path == "/api/credentials":
                self.respond_json(
                    200,
                    {
                        "configured": (
                            workspace.configured_credentials_available()
                            if credentials_from_config
                            else self.browser_credentials() is not None
                        ),
                        "source": "config_file"
                        if credentials_from_config
                        else "browser_session",
                        "authentication_verified": False,
                    },
                )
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
                    task_id = parse_qs(url.query).get("task_id", [""])[0]
                    with workspace.read_queries() as queries:
                        report = queries.campaign_summary(target, task_id)
                except (OSError, ValueError):
                    self.respond_json(404, {"error": "没有可读取的研究复盘"})
                else:
                    self.respond_json(200, report)
                return
            if self.path != "/api/status":
                self.send_error(404)
                return
            try:
                with workspace.read_queries() as queries:
                    report = queries.workspace_report(
                        config=research_config_path(agent_args, root)
                    )
                payload = json.dumps(report, ensure_ascii=False).encode("utf-8")
            except (
                OSError,
                ValueError,
                TypeError,
                KeyError,
                subprocess.SubprocessError,
            ):
                self.respond_json(503, {"error": "Agent status unavailable"})
                return
            self.respond(200, "application/json; charset=utf-8", payload)

    Handler.workspace_resources = workspace
    return Handler
