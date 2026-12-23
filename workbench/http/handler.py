"""HTTP adapter for the local Chinese Alpha Workbench."""

from contextlib import contextmanager
from http.cookies import CookieError, SimpleCookie
import json
import re
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from workbench.http.vue_assets import resolve_vue_asset
from secrets import token_urlsafe
from threading import Lock
from time import monotonic
from urllib.parse import parse_qs, urlsplit

from alpha_research.domain.catalog import CatalogVersionChanged
from alpha_research.domain.profile_build import ProfilePlanConflict
from alpha_research.domain.platform_failures import CatalogRateLimitError
from alpha_research.observability import get_logger, failure_detail

from alpha_research.application.task_configuration import listed_models
from workbench.application.database_views import DatabaseViews
from workbench.application.database_directory import DatabaseDirectory
from workbench.persistence.records import WorkbenchRecordConflict
from alpha_research.domain.catalog_storage import CatalogStorageError
from alpha_research.domain.task_execution import TaskStorageError
from workbench.application.workspace import WorkbenchWorkspace
from workbench.application.commands import WorkbenchCommands

logger = get_logger(__name__)
_POLL_ROUTES = {"/api/status", "/api/tasks", "/api/launch", "/api/launches", "/api/slots"}
_KNOWN_ROUTES = _POLL_ROUTES | {"/", "/api/database", "/api/database/export", "/api/database/delete", "/api/runtime-history", "/api/simulation-results", "/api/prestudy-results", "/api/alpha-results", "/api/record-page", "/api/campaigns", "/api/campaign-detail", "/api/credentials", "/api/research", "/api/plan", "/api/workbench-records", "/api/catalog/pull", "/api/catalog/settings", "/api/catalog/datasets", "/api/catalog/fields", "/api/evaluations", "/api/models", "/api/research-summary", "/api/data-profiles", "/api/data-profiles/structure", "/api/data-profiles/members", "/api/data-profiles/graph", "/api/intelligence/history", "/api/intelligence/feedback", "/api/intelligence/tasks", "/api/data-intelligence/taxonomy", "/api/data-intelligence/category-taxonomy", "/api/data-intelligence/refresh-taxonomy", "/api/research-intelligence/directions", "/api/research-intelligence/assets", "/api/field-prestudy"}


def _log_route(path):
    route = str(path).split("?", 1)[0]
    if route in _KNOWN_ROUTES or route == "/api/intelligence/profile-plans":
        return route
    if re.fullmatch(r"/api/tasks/[0-9a-f]{32}/(?:status|events|detail)", route):
        return route
    return "<unknown>"

WORKBENCH = Path(__file__).resolve().parents[1]
PROJECT = WORKBENCH.parent
COOKIE_NAME = "alpha_workbench_session"
SESSION_SECONDS = 86400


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
    workspace = WorkbenchWorkspace(arguments=agent_args, transport=runtime_transport)
    if runtime_transport is not None:
        workspace.open()
    commands = WorkbenchCommands(workspace)
    database = workspace.database

    class Handler(BaseHTTPRequestHandler):
        def handle_one_request(self):
            self._request_started = monotonic()
            return super().handle_one_request()

        @contextmanager
        def _response_output(self, code):
            """Keep socket write failures out of application error and retry paths."""
            status = int(code)
            route = _log_route(getattr(self, "path", ""))
            method = getattr(self, "command", "")
            method = method if method in {"GET", "POST", "HEAD", "OPTIONS"} else "OTHER"
            try:
                yield
            except OSError as exc:
                self.close_connection = True
                elapsed = (monotonic() - self._request_started) * 1000
                if isinstance(exc, (ConnectionAbortedError, ConnectionResetError, BrokenPipeError)):
                    log = logger.warning if method == "POST" else logger.debug
                    outcome = "响应连接已断开"
                else:
                    log = logger.error
                    outcome = "响应写入失败"
                log("HTTP %s method=%s route=%s intended_code=%s elapsed_ms=%.1f error=%s",
                    outcome, method, route, status, elapsed, failure_detail(exc))
                return
            elapsed = (monotonic() - self._request_started) * 1000
            log = (logger.error if status >= 500 else logger.warning if status >= 400
                   else logger.debug if method == "GET" and (route in _POLL_ROUTES or route.startswith("/api/tasks/"))
                   else logger.info)
            log("HTTP %s %s status=%s elapsed_ms=%.1f", method, route, status, elapsed)

        def log_message(self, format, *args):
            # send_response logs before any bytes are sent and includes the raw URL.
            # Only _response_output records the delivery outcome.
            pass

        def log_error(self, format, *args):
            logger.debug("HTTP 协议错误 route=%s", _log_route(getattr(self, "path", "")))

        def send_error(self, code, message=None, explain=None):
            with self._response_output(code):
                super().send_error(code, message, explain)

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
                if self.path == "/api/workbench-records":
                    self.send_header("X-Records-Source", "postgresql")
            with self._response_output(code):
                self.end_headers()
                self.wfile.write(body)

        def respond_json(self, code, payload, cookie=None, etag=None):
            self.respond(
                code,
                "application/json; charset=utf-8",
                json.dumps(payload, ensure_ascii=False, default=str, allow_nan=False).encode("utf-8"),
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
                "/api/database/delete",
                "/api/plan",
                "/api/tasks",
                "/api/catalog/pull",
                "/api/intelligence/tasks",
                "/api/intelligence/profile-plans",
                "/api/intelligence/feedback",
                "/api/data-intelligence/taxonomy",
                "/api/data-intelligence/category-taxonomy",
                "/api/data-intelligence/refresh-taxonomy",
                "/api/research-intelligence/directions",
                "/api/field-prestudy",
            }:
                self.send_error(404)
                return
            if self.headers.get_content_type() != "application/json":
                self.respond_json(415, {"error": "请求必须使用 JSON"})
                return
            request = None
            try:
                length = int(self.headers.get("Content-Length", "0"))
                maximum = (
                    5 * 1024 * 1024 if self.path == "/api/workbench-records"
                    else 2 * 1024 * 1024 if self.path in {"/api/intelligence/profile-plans", "/api/catalog/pull"}
                    else 256 * 1024 if self.path in {"/api/data-intelligence/taxonomy", "/api/data-intelligence/category-taxonomy", "/api/data-intelligence/refresh-taxonomy", "/api/research-intelligence/directions"}
                    else 16384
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
                if self.path == "/api/database/delete":
                    self.respond_json(200, database.remove(request))
                    return
                if self.path == "/api/workbench-records":
                    revision = self.headers.get("If-Match", "")
                    if not re.fullmatch(r'"[0-9a-f]{64}"', revision):
                        self.respond_json(
                            428, {"error": "保存前必须读取最新工作台记录"}
                        )
                        return
                    try:
                        saved, current_etag = database.save(request, revision)
                    except WorkbenchRecordConflict as exc:
                        self.respond_json(412, {"error": str(exc)})
                    else:
                        self.respond_json(200, saved, etag=current_etag)
                    return
                credentials = (
                    None if credentials_from_config else self.browser_credentials()
                )
                local_control = isinstance(request, dict) and (
                    (self.path == "/api/research" and request.get("action") in ("stop", "delete"))
                    or (self.path == "/api/tasks" and request.get("action") in ("stop", "delete", "rename"))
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
            except CatalogRateLimitError as exc:
                self.respond_json(429, {"error": "平台目录限流", "retry_after_seconds": exc.retry_after_seconds})
            except (CatalogStorageError, TaskStorageError) as exc:
                self._database_error(exc)
            except (ProfilePlanConflict, CatalogVersionChanged) as exc:
                self.respond_json(409, {"error": str(exc), "code": "PROFILE_PLAN_CHANGED"})
            except (UnicodeError, json.JSONDecodeError):
                self.respond_json(400, {"error": "无法读取请求"})
            except ValueError as exc:
                self.respond_json(400, {"error": str(exc)})
            except (OSError, RuntimeError, KeyError, TypeError) as exc:
                logger.error("HTTP 操作失败 route=%s error=%s", _log_route(self.path), failure_detail(exc))
                self.respond_json(503, {"error": "无法完成研究操作，请核对任务记录和平台连接"})

        def _database_error(self, exc):
            code, message = {
                "DATABASE_NOT_CONFIGURED": (503, "未配置 PostgreSQL 研究库连接"),
                "DATABASE_ACCESS_DENIED": (403, "当前工作台未获此操作权限"),
                "TASK_NOT_FOUND": (404, "找不到任务"),
                "CATALOG_NOT_CURRENT": (409, "目录尚未拉取或已过期，请刷新平台目录"),
                "CATALOG_NOT_FOUND": (404, "没有当前范围的目录，请先刷新上级目录"),
                "ACCOUNT_RUNTIME_BUSY": (409, "另一调度器持有账号，任务仍在数据库队列中"),
                "TASK_CHANGED": (409, "任务版本已变化，请刷新后核对"),
                "TASK_REJECTED": (409, "任务状态或证据不允许该操作"),
                "EVIDENCE_NOT_FOUND": (404, "找不到可导出的原件"),
            }.get(exc.code, (503, "研究库暂不可用，请检查服务配置和连接"))
            self.respond_json(code, {"error": message, "code": exc.code})

        def _database_get(self, url):
            try:
                params = parse_qs(url.query, keep_blank_values=True, strict_parsing=True)
                if any(len(values) != 1 for values in params.values()):
                    raise ValueError
                if url.path == "/api/database":
                    self.respond_json(200, database.report({key: values[0] for key, values in params.items()}))
                elif set(params) == {"id"}:
                    raw, etag = database.export(params["id"][0])
                    self.respond(200, "application/octet-stream", raw, etag=etag)
                else:
                    raise ValueError
            except (CatalogStorageError, TaskStorageError) as exc:
                self._database_error(exc)
            except (ValueError, TypeError):
                self.respond_json(400, {"error": "研究库查询参数无效"})

        def do_GET(self):
            if self.headers.get("Host") != f"127.0.0.1:{port}":
                self.send_error(403)
                return
            url = urlsplit(self.path)
            if url.path in {"/api/database", "/api/database/export"}:
                return self._database_get(url)
            if url.path in {"/vue", "/vue/"}:
                # Keep the former preview URL as a one-way compatibility alias.
                self.send_response(308)
                self.send_header("Location", "/")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", "0")
                with self._response_output(308):
                    self.end_headers()
                return
            if url.path == "/" or url.path.startswith("/assets/"):
                try:
                    path, content_type = resolve_vue_asset(self.path)
                    self.respond(200, content_type, path.read_bytes())
                except ValueError:
                    self.respond(404, "text/plain; charset=utf-8", "工作台静态资源路径无效".encode("utf-8"))
                except (FileNotFoundError, OSError):
                    code = 503 if url.path == "/" else 404
                    message = (
                        "Vue 工作台尚未构建：请在 workbench/frontend 运行 npm ci 和 npm run build"
                        if code == 503 else "工作台静态资源不存在"
                    )
                    self.respond(code, "text/plain; charset=utf-8", message.encode("utf-8"))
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
                    self.respond_json(200, listed_models(agent_args))
                except (OSError, ValueError) as exc:
                    logger.error("HTTP 操作失败 route=%s error=%s", _log_route(self.path), failure_detail(exc))
                    self.respond_json(503, {"error": "模型注册中心不可用"})
                return
            if url.path == "/api/record-page":
                try:
                    from workbench.application.record_queries import record_page
                    query = parse_qs(url.query, keep_blank_values=True, strict_parsing=True)
                    if set(query) - {"kind", "page", "page_size", "q", "direction"} or any(len(v) != 1 for v in query.values()):
                        raise ValueError("手工记录查询参数无效")
                    params = {key: values[0] for key, values in query.items()}
                    if "kind" not in params:
                        raise ValueError("缺少手工记录类型")
                    for key in ("page", "page_size"):
                        if key in params:
                            params[key] = int(params[key])
                    report = record_page(snapshot=database.read(), **params)
                    report.update(source="postgresql", writable=database.manual_writable)
                except ValueError as exc:
                    self.respond_json(400, {"error": str(exc)})
                except (OSError, KeyError, TypeError, RuntimeError) as exc:
                    logger.error("HTTP 操作失败 route=%s error=%s", _log_route(self.path), failure_detail(exc))
                    self.respond_json(503, {"error": "手工记录暂不可读取"})
                else:
                    self.respond_json(200, report)
                return
            if self.path == "/api/workbench-records":
                try:
                    payload, revision = database.read()
                    self.respond_json(200, payload, etag=revision)
                except (TaskStorageError, CatalogStorageError) as exc:
                    self._database_error(exc)
                except (OSError, ValueError) as exc:
                    logger.error("HTTP 操作失败 route=%s error=%s", _log_route(self.path), failure_detail(exc))
                    self.respond_json(503, {"error": "项目工作台记录不可读取"})
                return
            try:
                query = parse_qs(url.query, keep_blank_values=True, strict_parsing=True)
                if any(len(v) != 1 for v in query.values()):
                    raise ValueError("查询参数重复")
                params = {k: v[0] for k, v in query.items()}
                if url.path in {"/api/catalog/settings", "/api/catalog/datasets", "/api/catalog/fields",
                                "/api/data-profiles", "/api/data-profiles/structure", "/api/data-profiles/members",
                                "/api/data-profiles/graph", "/api/intelligence/history", "/api/research-intelligence/assets",
                                "/api/research-intelligence/directions"}:
                    credentials = None if credentials_from_config else self.browser_credentials()
                    if params.get("refresh") == "1" and not credentials_from_config and credentials is None:
                        self.respond_json(401, {"error": "请先设置 BRAIN 凭证"})
                        return
                    data = DatabaseDirectory(workspace, credentials).query(url.path, params)
                else:
                    data = DatabaseViews(database, agent_args).query(url.path, params)
                self.respond_json(200, data)
            except (TaskStorageError, CatalogStorageError) as exc:
                self._database_error(exc)
            except CatalogVersionChanged as exc:
                self.respond_json(409, {"error": str(exc)})
            except (KeyError, ValueError, TypeError):
                self.respond_json(400, {"error": "查询参数或范围无效"})
            except LookupError:
                self.send_error(404)
            except (OSError, RuntimeError) as exc:
                logger.error("HTTP 操作失败 route=%s error=%s", _log_route(self.path), failure_detail(exc))
                self.respond_json(503, {"error": "研究查询暂不可用"})

    Handler.workspace_resources = workspace
    return Handler
