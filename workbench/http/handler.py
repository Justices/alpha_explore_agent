"""HTTP adapter for the local Chinese Alpha Workbench."""

import json
import re
from workbench.http.vue_assets import resolve_vue_asset
from time import monotonic
from urllib.parse import parse_qs, urlsplit

from alpha_research.domain.catalog import CatalogVersionChanged
from alpha_research.domain.profile_build import ProfilePlanConflict
from alpha_research.domain.platform_failures import CatalogRateLimitError
from alpha_research.observability import failure_detail

from alpha_research.application.task_configuration import listed_models
from alpha_research.application.database import uses_brain_login
from workbench.application.database_views import DatabaseViews
from workbench.application.database_directory import DatabaseDirectory
from workbench.persistence.records import WorkbenchRecordConflict
from alpha_research.domain.catalog_storage import CatalogStorageError
from alpha_research.domain.task_execution import TaskStorageError
from workbench.application.workspace import WorkbenchWorkspace
from workbench.application.commands import WorkbenchCommands
from workbench.application.brain_login import LoginError

from workbench.http.errors import database_failure
from workbench.http.output import LOGIN_ROUTES, WorkbenchOutput, log_route, logger
from workbench.http.sessions import BrowserSessions


def handler_for(
    agent_args,
    port,
    *,
    credentials_from_config=False,
    credential_store=None,
    runtime_transport=None,
    monotonic_fn=None,
):
    if credential_store is not None and credentials_from_config:
        raise ValueError("Choose one credential source")
    monotonic_fn = monotonic if monotonic_fn is None else monotonic_fn
    origin = f"http://127.0.0.1:{port}"
    workspace = WorkbenchWorkspace(arguments=agent_args, transport=runtime_transport)
    try:
        sessions = BrowserSessions(workspace, port, clock=monotonic_fn, store=credential_store,
                                   file_mode=credentials_from_config,
                                   brain=runtime_transport is None and uses_brain_login())
        if runtime_transport is not None:
            workspace.open()
    except Exception:
        workspace.close()
        raise

    class Handler(WorkbenchOutput):
        def bound_revision(self):
            return sessions.legacy(sessions.token(self.headers) if self else None)[1]

        def login_response(self, request=None):
            try:
                token = sessions.token(self.headers)
                if self.command == "POST":
                    result, cookie = sessions.change(token, self.path, request)
                else:
                    result, cookie = sessions.status(token), None
            except LoginError as exc:
                self.respond_json(exc.status, {"code": exc.code, "error": str(exc)})
            except (CatalogStorageError, TaskStorageError) as exc:
                self._database_error(exc)
            except OSError:
                self.respond_json(503, {"code": "VAULT_UNAVAILABLE", "error": "本机系统凭据库不可用，请检查访问权限。"})
            else:
                self.respond_json(200, dict(result, research_duplicate_guard=True, research_goal_criteria=True), cookie)

        def do_POST(self):
            if (
                self.headers.get("Host") != f"127.0.0.1:{port}"
                or self.headers.get("Origin") != origin
            ):
                self.respond_json(403, {"error": "请通过本机工作台启动研究"})
                return
            if self.path not in LOGIN_ROUTES and self.path not in {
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
                    else 256 * 1024 if self.path in {"/api/tasks", "/api/research"}
                    else 16384
                )
                if not 0 < length <= maximum:
                    raise ValueError("请求大小无效")
                self.connection.settimeout(5)
                request = json.loads(self.rfile.read(length))
                if self.path in LOGIN_ROUTES or self.path == "/api/credentials":
                    self.login_response(request)
                    return
                workspace, credentials = sessions.resolve(self.headers, require=True)
                database = workspace.database
                commands = WorkbenchCommands(workspace)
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
                local_control = (isinstance(request, dict) and self.path in ("/api/research", "/api/tasks")
                                 and request.get("action") in ("stop", "delete", "rename", "settle_batch",
                                                                "settle_probe", "abandon_group", "recover", "reconcile"))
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
                    and not sessions.login
                    and credentials is None
                ):
                    self.respond_json(
                        401, {"error": "请先设置 BRAIN 凭证，凭证有效期为 24 小时"}
                    )
                    return
                self.respond_json(*commands.execute(self.path, request, credentials))
            except LoginError as exc:
                self.respond_json(exc.status, {"code": exc.code, "error": str(exc)})
            except CatalogRateLimitError as exc:
                self._limited(exc)
            except (CatalogStorageError, TaskStorageError) as exc:
                self._database_error(exc)
            except (ProfilePlanConflict, CatalogVersionChanged) as exc:
                self.respond_json(409, {"error": str(exc), "code": "PROFILE_PLAN_CHANGED"})
            except (UnicodeError, json.JSONDecodeError):
                self.respond_json(400, {"error": "无法读取请求"})
            except ValueError as exc:
                self.respond_json(400, {"error": str(exc)})
            except (OSError, RuntimeError, KeyError, TypeError) as exc:
                logger.error("HTTP 操作失败 route=%s error=%s", log_route(self.path), failure_detail(exc))
                self.respond_json(503, {"error": "无法完成研究操作，请核对任务记录和平台连接"})

        def _limited(self, exc):
            self.respond_json(429, {"error": "平台目录限流", "code": "CATALOG_RATE_LIMITED",
                                    "retry_after_seconds": exc.retry_after_seconds})

        def _database_error(self, exc):
            status, body = database_failure(exc)
            if status >= 500:
                code = exc.code if re.fullmatch(r"[A-Z][A-Z0-9_]{0,63}", exc.code) else "UNKNOWN"
                logger.error("HTTP 研究库请求失败 route=%s code=%s", log_route(self.path), code)
            self.respond_json(status, body)

        def _database_get(self, url, database):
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
            workspace, credentials = sessions.workspace, None
            if url.path.startswith("/api/") and url.path not in {"/api/credentials", "/api/models"}:
                if (self.headers.get("Origin", origin) != origin
                        or self.headers.get("Sec-Fetch-Site", "same-origin") != "same-origin"):
                    self.respond_json(403, {"error": "请通过本机工作台访问。"})
                    return
                try:
                    query = parse_qs(url.query)
                    require = (url.path == "/api/database/export" or "1" in query.get("refresh", ())
                               or "platform" in query.get("filter_source", ()))
                    workspace, credentials = sessions.resolve(self.headers, require=require)
                except LoginError as exc:
                    self.respond_json(exc.status, {"code": exc.code, "error": str(exc)})
                    return
            database = workspace.database
            if url.path in {"/api/database", "/api/database/export"}:
                return self._database_get(url, database)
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
                self.login_response()
                return
            if self.path == "/api/models":
                try:
                    self.respond_json(200, listed_models(agent_args))
                except (OSError, ValueError) as exc:
                    logger.error("HTTP 操作失败 route=%s error=%s", log_route(self.path), failure_detail(exc))
                    self.respond_json(503, {"error": "模型注册中心不可用"})
                return
            if url.path == "/api/record-page":
                try:
                    from workbench.application.record_queries import record_page
                    query = parse_qs(url.query, keep_blank_values=True, strict_parsing=True)
                    if set(query) - {"kind", "page", "page_size", "page_version", "q", "direction"} or any(len(v) != 1 for v in query.values()):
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
                except (TaskStorageError, CatalogStorageError) as exc:
                    self._database_error(exc)
                except (OSError, KeyError, TypeError, RuntimeError) as exc:
                    logger.error("HTTP 操作失败 route=%s error=%s", log_route(self.path), failure_detail(exc))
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
                    logger.error("HTTP 操作失败 route=%s error=%s", log_route(self.path), failure_detail(exc))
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
                    if params.get("refresh") == "1" and not credentials_from_config and not sessions.login and credentials is None:
                        self.respond_json(401, {"error": "请先设置 BRAIN 凭证"})
                        return
                    data = DatabaseDirectory(workspace, credentials).query(url.path, params)
                else:
                    data = DatabaseViews(database, agent_args).query(url.path, params)
                self.respond_json(200, data)
            except LoginError as exc:
                self.respond_json(exc.status, {"code": exc.code, "error": str(exc)})
            except (TaskStorageError, CatalogStorageError) as exc:
                self._database_error(exc)
            except CatalogRateLimitError as exc:
                self._limited(exc)
            except CatalogVersionChanged as exc:
                self.respond_json(409, {"error": str(exc)})
            except (KeyError, ValueError, TypeError):
                self.respond_json(400, {"error": "查询参数或范围无效"})
            except LookupError:
                self.send_error(404)
            except (OSError, RuntimeError) as exc:
                logger.error("HTTP 操作失败 route=%s error=%s", log_route(self.path), failure_detail(exc))
                self.respond_json(503, {"error": "研究查询暂不可用"})

    Handler.workspace_resources = workspace
    Handler.login_required = sessions.login is not None
    Handler.default_database = sessions.workspace.database
    return Handler
