"""HTTP adapter for the local Chinese Alpha Workbench."""

from contextlib import contextmanager
from http.cookies import CookieError, SimpleCookie
import json
import re
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from workbench.http.vue_assets import resolve_vue_asset
import subprocess
from secrets import token_urlsafe
from threading import Lock
from time import monotonic
from urllib.parse import parse_qs, urlsplit

from alpha_research.state.paths import default_state_root, expand_path
from alpha_research.domain.catalog import CatalogVersionChanged
from alpha_research.domain.profile_build import ProfilePlanConflict
from alpha_research.domain.platform_failures import CatalogRateLimitError
from alpha_research.domain.field_filters import FIELD_FILTER_KEYS
from alpha_research.state.writer_lock import WriterLockError
from alpha_research.observability import get_logger, failure_detail

logger = get_logger(__name__)
_POLL_ROUTES = {"/api/status", "/api/tasks", "/api/launch", "/api/launches", "/api/slots"}
_KNOWN_ROUTES = _POLL_ROUTES | {"/", "/api/runtime-history", "/api/simulation-results", "/api/prestudy-results", "/api/alpha-results", "/api/record-page", "/api/campaigns", "/api/campaign-detail", "/api/credentials", "/api/research", "/api/plan", "/api/workbench-records", "/api/catalog/pull", "/api/catalog/settings", "/api/catalog/datasets", "/api/catalog/fields", "/api/evaluations", "/api/models", "/api/research-summary", "/api/data-profiles", "/api/data-profiles/structure", "/api/data-profiles/members", "/api/data-profiles/graph", "/api/intelligence/history", "/api/intelligence/feedback", "/api/intelligence/tasks", "/api/data-intelligence/taxonomy", "/api/data-intelligence/category-taxonomy", "/api/data-intelligence/refresh-taxonomy", "/api/research-intelligence/directions", "/api/research-intelligence/assets", "/api/field-prestudy"}


def _log_route(path):
    route = str(path).split("?", 1)[0]
    if route in _KNOWN_ROUTES or route == "/api/intelligence/profile-plans":
        return route
    if re.fullmatch(r"/api/tasks/[0-9a-f]{32}/(?:status|events|detail)", route):
        return route
    return "<unknown>"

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
            with self._response_output(code):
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
            except (ProfilePlanConflict, CatalogVersionChanged) as exc:
                self.respond_json(409, {"error": str(exc), "code": "PROFILE_PLAN_CHANGED"})
            except WriterLockError:
                self.respond_json(
                    409, {"error": "研究工作区正在使用，请等待当前操作结束"}
                )
            except (UnicodeError, json.JSONDecodeError):
                self.respond_json(400, {"error": "无法读取请求"})
            except ValueError as exc:
                self.respond_json(400, {"error": str(exc)})
            except (OSError, RuntimeError, KeyError, TypeError) as exc:
                logger.error("HTTP 操作失败 route=%s error=%s", _log_route(self.path), failure_detail(exc))
                self.respond_json(
                    503, {"error": ("本地文件尚未清理完成，请关闭占用文件后重试删除"
                                   if self.path in {"/api/research", "/api/tasks"} and isinstance(request, dict)
                                   and request.get("action") == "delete"
                                   else "无法完成研究操作，请核对任务记录和平台连接")}
                )

        def _get_data_profiles(self, url):
            try:
                credentials = None if credentials_from_config else self.browser_credentials()
                if (credentials_from_config and not workspace.configured_credentials_available()
                        or not credentials_from_config and credentials is None):
                    self.respond_json(401, {"error": "请先设置 BRAIN 凭证"})
                    return
                query = parse_qs(url.query, keep_blank_values=True, strict_parsing=True)
                allowed = {"kind", "region", "delay", "universe", "dataset_id", "q", "page", "page_size", "field_type"} | FIELD_FILTER_KEYS
                structure = url.path == "/api/data-profiles/structure"
                gaps = not structure and query.get("kind") == ["diagnostic_gaps"]
                if gaps:
                    allowed = {"kind", "region", "delay", "universe", "dataset_id", "field_id",
                               "target_sha256", "requested"}
                    if set(query) != allowed:
                        raise ValueError("补测范围不完整")
                elif structure:
                    allowed = {"kind", "region", "delay", "universe", "dataset_id"}
                    if query.get("kind") == ["family_members"]:
                        allowed |= {"family_id", "taxonomy_sha256", "q", "page", "page_size"}
                        if not query.get("family_id", [""])[0] or not query.get("dataset_id", [""])[0]:
                            raise ValueError("请选择 Dataset 和字段族")
                    if not {"region", "delay", "universe"} <= set(query):
                        raise ValueError("请选择完整范围")
                elif query.get("kind", ["scopes"])[0] not in {"scopes", "datasets", "fields"}:
                    raise ValueError("画像类型无效")
                if set(query) - allowed or any(len(v) != 1 for v in query.values()):
                    raise ValueError("画像查询参数无效")
                params = {k: v[0] for k, v in query.items()}
                for key in ("delay", "page", "page_size"):
                    if key in params:
                        params[key] = int(params[key])
                if not structure and not gaps:
                    params["filters"] = {key: params.pop(key) for key in FIELD_FILTER_KEYS if key in params}
                elif params.get("kind") == "family_members":
                    params.setdefault("taxonomy_sha256", None)
                account = workspace.account
                client = None
                if account is not None:
                    if credentials is not None and credentials["username"] != account.client.catalog_account:
                        self.respond_json(403, {"error": "画像账号与当前工作区不一致"})
                        return
                    runtime = account
                else:
                    # Construct an identity-only client. Reading catalog_account
                    # loads credentials but never authenticates or creates a key.
                    from types import SimpleNamespace
                    from alpha_research.integrations.brain.client import BrainHttpClient
                    from alpha_research.state.paths import CATALOG_SNAPSHOT_ROOT
                    client = BrainHttpClient(credentials=credentials)
                    runtime = SimpleNamespace(
                        state_root=workspace.root / "state",
                        snapshot_root=CATALOG_SNAPSHOT_ROOT,
                        client=client,
                    )
                try:
                    with workspace.read_queries(runtime=runtime) as queries:
                        report = queries.data_profiles(**params)
                finally:
                    if client is not None:
                        client.close()
                self.respond_json(200, report)
            except CatalogVersionChanged as exc:
                self.respond_json(409, {"error": str(exc)})
            except ValueError:
                self.respond_json(400, {"error": "画像查询参数无效"})
            except (OSError, RuntimeError, KeyError, TypeError) as exc:
                logger.error("HTTP 操作失败 route=%s error=%s", _log_route(self.path), failure_detail(exc))
                self.respond_json(503, {"error": "本地画像暂不可读取"})

        def _get_simulation_results(self, url):
            try:
                query = parse_qs(url.query, keep_blank_values=True, strict_parsing=True)
                allowed = {"page", "page_size", "q", "direction", "task_id"}
                if url.path == "/api/simulation-results":
                    allowed |= {"ids", "verified_only"}
                if set(query) - allowed or any(len(v) != 1 for v in query.values()):
                    raise ValueError("回测查询参数无效")
                params = {key: value[0] for key, value in query.items()}
                for key in ("page", "page_size"):
                    if key in params:
                        params[key] = int(params[key])
                with workspace.read_queries() as queries:
                    if url.path == "/api/prestudy-results":
                        if not params.get("task_id"):
                            raise ValueError("字段预研结果必须指定 Task ID")
                        result = queries.prestudy_results(**params)
                    else:
                        if "ids" in params:
                            params["ids"] = json.loads(params["ids"])
                        if "verified_only" in params:
                            if params["verified_only"] not in {"0", "1"}:
                                raise ValueError("回测证据筛选无效")
                            params["verified_only"] = params["verified_only"] == "1"
                        result = queries.simulation_results(**params)
            except ValueError as exc:
                self.respond_json(400, {"error": str(exc)})
            except (OSError, TypeError, KeyError, RuntimeError) as exc:
                logger.error("HTTP 操作失败 route=%s error=%s", _log_route(self.path), failure_detail(exc))
                self.respond_json(503, {"error": "本地回测证据暂不可读取"})
            else:
                self.respond_json(200, result)

        def _get_alpha_results(self, url):
            try:
                from alpha_research.application.queries.alpha_results import FILTERS, alpha_page, manual_items
                query = parse_qs(url.query, keep_blank_values=True, strict_parsing=True)
                if set(query) - (FILTERS | {"source", "page", "page_size", "direction", "ids"}) or any(len(v) != 1 for v in query.values()):
                    raise ValueError("Alpha 查询参数无效")
                params = {key: value[0] for key, value in query.items()}
                source = params.pop("source", "agent")
                filters = {key: params.pop(key) for key in FILTERS if key in params}
                for key in ("page", "page_size"):
                    if key in params:
                        params[key] = int(params[key])
                if "ids" in params:
                    params["ids"] = json.loads(params["ids"])
                if source == "agent":
                    with workspace.read_queries() as queries:
                        result = queries.alpha_results(filters=filters, **params)
                elif source == "manual":
                    records = load_workbench_records(root)
                    result = alpha_page(manual_items(records), filters=filters, **params)
                    result["revision"] = workbench_revision(records)
                else:
                    raise ValueError("Alpha 来源无效")
            except ValueError as exc:
                self.respond_json(400, {"error": str(exc)})
            except (OSError, TypeError, KeyError, RuntimeError) as exc:
                logger.error("HTTP 操作失败 route=%s error=%s", _log_route(self.path), failure_detail(exc))
                self.respond_json(503, {"error": "Alpha 成果暂不可读取"})
            else:
                self.respond_json(200, result)

        def _get_evaluations(self, url):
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
            except (OSError, TypeError, KeyError) as exc:
                logger.error("HTTP 操作失败 route=%s error=%s", _log_route(self.path), failure_detail(exc))
                self.respond_json(503, {"error": "审核记录暂不可读取"})
            else:
                self.respond_json(200, report)

        def _get_catalog_or_intelligence(self, url):
            try:
                query = parse_qs(
                    url.query, keep_blank_values=True, strict_parsing=True
                )
                allowed = (
                    {"refresh"}
                    if url.path == "/api/catalog/settings"
                    else {"region", "delay", "universe", "category", "refresh", "page", "page_size", "q", "direction"}
                    if url.path == "/api/catalog/datasets"
                    else {"region", "delay", "universe", "category", "dataset_id",
                          "q", "field_type", "cursor", "page_size", "refresh", "filter_source"} | FIELD_FILTER_KEYS
                    if url.path == "/api/catalog/fields"
                    else {"kind", "region", "delay", "universe", "catalog_sha256", "taxonomy_sha256",
                          "filter", "page", "page_size", "q", "version"}
                    if url.path == "/api/data-profiles/structure" and query.get("kind") == ["scope_members"]
                    else {"kind", "region", "delay", "universe", "category", "dataset_id", "refresh", "page", "page_size", "q", "direction"}
                    if url.path == "/api/data-profiles/structure"
                    else {"region", "delay", "universe", "dataset_id", "page", "page_size", "q", "axis", "label", "version"}
                    if url.path == "/api/data-profiles/members"
                    else {"region", "delay", "universe", "dataset_id", "category_id", "axis", "offset", "limit", "version"}
                    if url.path == "/api/data-profiles/graph"
                    else {"region", "delay", "universe", "dataset_id", "direction_id", "after", "limit"}
                    if url.path == "/api/research-intelligence/directions"
                    else {"region", "delay", "universe", "dataset_id", "kind", "after", "limit"}
                    if url.path == "/api/research-intelligence/assets"
                    else {"region", "delay", "universe", "dataset_id", "category_id", "direction_id", "offset", "limit", "view",
                          "kind", "entity_id", "sha256"}
                    if url.path == "/api/intelligence/history"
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
                    result = workspace.slot_status()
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
                    if (credentials is not None and workspace.account is not None
                            and credentials["username"] != workspace.account.client.catalog_account):
                        self.respond_json(403, {"error": "目录账号与当前工作区不一致"})
                        return
                    catalog = workspace.catalog
                    if url.path == "/api/catalog/settings":
                        result = catalog.settings(refresh == "1")
                    elif url.path == "/api/catalog/fields":
                        if not all(params.get(key) for key in ("region", "delay", "universe")):
                            raise ValueError("请选择完整的平台研究范围")
                        result = catalog.fields(
                            region=params["region"], delay=int(params["delay"]),
                            universe=params.get("universe"), category=params.get("category") or None,
                            dataset_id=params.get("dataset_id") or None, q=params.get("q", ""),
                            field_type=params.get("field_type") or None, cursor=params.get("cursor") or None,
                            page_size=int(params.get("page_size", "25")), refresh=refresh == "1",
                            filters={key: params[key] for key in FIELD_FILTER_KEYS if key in params},
                            **({"filter_source": params["filter_source"]} if "filter_source" in params else {}),
                        )
                        with workspace.read_queries() as queries:
                            result = queries.merge_catalog_field_profiles(result)
                        from workbench.application.intelligence import WorkbenchIntelligence
                        result = WorkbenchIntelligence(catalog, workspace.root).enrich_fields(result)
                    elif url.path == "/api/data-profiles/structure":
                        from workbench.application.intelligence import WorkbenchIntelligence
                        if (params.get("delay") not in {"0", "1"} or not all(
                                re.fullmatch(r"[A-Za-z0-9_-]+", params.get(key, ""))
                                for key in ("region", "universe"))):
                            raise ValueError("请选择完整的平台研究范围")
                        scope = {"region": params["region"], "delay": int(params["delay"]),
                                 "universe": params["universe"]}
                        intelligence = WorkbenchIntelligence(catalog, workspace.root)
                        if params.get("kind") == "scope_members":
                            result = intelligence.scope_member_page(
                                **scope, catalog_sha256=params.get("catalog_sha256"),
                                taxonomy_sha256=params.get("taxonomy_sha256"),
                                member_filter=params.get("filter", "all"), version=params.get("version"),
                                page=int(params.get("page", "1")), page_size=int(params.get("page_size", "20")),
                                q=params.get("q", ""))
                        elif params.get("kind") == "categories" and not params.get("dataset_id"):
                            result = intelligence.category_structure(
                                **scope, category=params.get("category") or None, refresh=refresh == "1",
                                page=int(params.get("page", "1")), page_size=int(params.get("page_size", "20")),
                                q=params.get("q", ""), direction=params.get("direction", "asc"))
                        elif params.get("kind") == "dataset" and params.get("dataset_id") and not params.get("category"):
                            result = intelligence.data.dataset(**scope, dataset_id=params["dataset_id"],
                                                               refresh=refresh == "1")
                        else:
                            raise ValueError("画像结构查询参数无效")
                    elif url.path == "/api/data-profiles/graph":
                        from workbench.application.intelligence import WorkbenchIntelligence
                        if not all(params.get(key) for key in ("region", "delay", "universe")):
                            raise ValueError("请选择完整的平台研究范围")
                        result = WorkbenchIntelligence(catalog, workspace.root).graph.query(
                            region=params["region"], delay=int(params["delay"]), universe=params["universe"],
                            dataset_id=params.get("dataset_id") or None, category_id=params.get("category_id") or None,
                            axis=params.get("axis") or None, offset=int(params.get("offset", "0")),
                            limit=int(params.get("limit", "25")), version=params.get("version") or None,
                        )
                    elif url.path == "/api/data-profiles/members":
                        from workbench.application.intelligence import WorkbenchIntelligence
                        if not all(params.get(key) for key in ("region", "delay", "universe", "dataset_id")):
                            raise ValueError("field member scope and Dataset required")
                        result = WorkbenchIntelligence(catalog, workspace.root).field_member_page(
                            region=params["region"], delay=int(params["delay"]),
                            universe=params["universe"], dataset_id=params["dataset_id"],
                            page=int(params.get("page", "1")), page_size=int(params.get("page_size", "25")),
                            q=params.get("q", ""), axis=params.get("axis") or None,
                            label=params.get("label") or None, version=params.get("version") or None,
                        )
                    elif url.path == "/api/research-intelligence/directions":
                        from workbench.application.intelligence import WorkbenchIntelligence
                        if not all(params.get(key) for key in ("region", "delay", "universe", "dataset_id")):
                            raise ValueError("请选择完整的平台研究范围和研究方向")
                        result = WorkbenchIntelligence(catalog, workspace.root).direction(
                            region=params["region"], delay=int(params["delay"]), universe=params["universe"],
                            dataset_id=params["dataset_id"], direction_id=params.get("direction_id") or None,
                            after=params.get("after") or None, limit=int(params.get("limit", "25")),
                        )
                    elif url.path == "/api/research-intelligence/assets":
                        from workbench.application.intelligence import WorkbenchIntelligence
                        if not all(params.get(key) for key in ("region", "delay", "universe", "dataset_id", "kind")):
                            raise ValueError("请选择完整的平台研究范围和知识类型")
                        result = WorkbenchIntelligence(catalog, workspace.root).assets(
                            region=params["region"], delay=int(params["delay"]), universe=params["universe"],
                            dataset_id=params["dataset_id"], kind=params["kind"],
                            after=params.get("after") or None, limit=int(params.get("limit", "25")),
                        )
                    elif url.path == "/api/intelligence/history":
                        from workbench.application.intelligence import WorkbenchIntelligence
                        if not all(params.get(key) for key in ("region", "delay", "universe")):
                            raise ValueError("请选择完整的平台研究范围")
                        result = WorkbenchIntelligence(catalog, workspace.root).history(
                            region=params["region"], delay=int(params["delay"]), universe=params["universe"],
                            dataset_id=params.get("dataset_id") or None, category_id=params.get("category_id") or None,
                            direction_id=params.get("direction_id") or None,
                            offset=int(params.get("offset", "0")), limit=int(params.get("limit", "25")),
                            kind=params.get("kind"), entity_id=params.get("entity_id"), sha256=params.get("sha256"),
                            view=params.get("view", "versions"),
                        )
                    else:
                        scope = dict(region=params.get("region"), delay=int(params.get("delay", "1")),
                                     universe=params.get("universe") or None,
                                     category=params.get("category") or None, refresh=refresh == "1")
                        if set(params) & {"page", "page_size", "q", "direction"}:
                            result = catalog.dataset_page(
                                **scope, page=int(params.get("page", "1")),
                                page_size=int(params.get("page_size", "20")),
                                q=params.get("q", ""), direction=params.get("direction", "asc"))
                        else:
                            result = catalog.datasets(**scope)
                self.respond_json(200, result)
            except CatalogRateLimitError as exc:
                self.respond_json(429, {"error": str(exc), "code": exc.code,
                                        "retry_after_seconds": exc.retry_after_seconds})
            except CatalogVersionChanged as exc:
                self.respond_json(409, {"error": str(exc)})
            except ValueError as exc:
                self.respond_json(400, {"error": str(exc)})
            except (OSError, RuntimeError, KeyError, TypeError) as exc:
                logger.error("HTTP 操作失败 route=%s error=%s", _log_route(self.path), failure_detail(exc))
                self.respond_json(
                    503, {"error": "BRAIN 平台目录或槽位状态暂不可读取，请重试"}
                )

        def _get_campaign_detail(self, url):
            try:
                query = parse_qs(url.query, keep_blank_values=True, strict_parsing=True)
                allowed = {"id", "task_id", "view", "page", "page_size", "q", "direction"}
                if set(query) - allowed or any(len(values) != 1 for values in query.values()):
                    raise ValueError("Campaign 详情查询参数无效")
                params = {key: values[0] for key, values in query.items()}
                target = params.pop("id", "")
                task_id = params.pop("task_id", "")
                params.setdefault("view", "subtasks")
                params["page"] = int(params.get("page", "1"))
                params["page_size"] = int(params.get("page_size", "20"))
                params.setdefault("q", "")
                params.setdefault("direction", "asc")
                if not target:
                    raise ValueError("缺少 Campaign ID")
                if params["page"] < 1 or not 1 <= params["page_size"] <= 100:
                    raise ValueError("Campaign 分页参数无效")
                if len(params["q"]) > 200 or params["direction"] not in {"asc", "desc"}:
                    raise ValueError("Campaign 搜索或排序参数无效")
                if params["view"] not in {"subtasks", "unresolved", "unselected_datasets", "selected_datasets"}:
                    raise ValueError("Campaign 详情视图无效")
            except ValueError as exc:
                self.respond_json(400, {"error": str(exc)})
                return
            try:
                with workspace.read_queries() as queries:
                    report = queries.campaign_detail(target, task_id, **params)
            except (OSError, ValueError) as exc:
                logger.error("HTTP 操作失败 route=%s error=%s", _log_route(self.path), failure_detail(exc))
                self.respond_json(404, {"error": "Campaign 详情不可读取"})
            else:
                self.respond_json(200, report)

        def _get_research_summary(self, url):
            try:
                query = parse_qs(url.query, keep_blank_values=True, strict_parsing=True)
                allowed = {"id", "task_id", "page", "page_size", "q", "direction"}
                if set(query) - allowed or any(len(values) != 1 for values in query.values()):
                    raise ValueError("研究复盘查询参数无效")
                params = {key: values[0] for key, values in query.items()}
                target = params.pop("id", "")
                task_id = params.pop("task_id", "")
                params["page"] = int(params.get("page", "1"))
                params["page_size"] = int(params.get("page_size", "20"))
                params.setdefault("q", "")
                params.setdefault("direction", "desc")
                if not target:
                    raise ValueError("缺少 Campaign ID")
                if params["page"] < 1 or not 1 <= params["page_size"] <= 100:
                    raise ValueError("研究复盘分页参数无效")
                if len(params["q"]) > 200 or params["direction"] not in {"asc", "desc"}:
                    raise ValueError("研究复盘搜索或排序参数无效")
            except ValueError as exc:
                self.respond_json(400, {"error": str(exc)})
                return
            try:
                with workspace.read_queries() as queries:
                    report = queries.campaign_summary(target, task_id, **params)
            except (OSError, ValueError, RuntimeError) as exc:
                logger.error("HTTP 操作失败 route=%s error=%s", _log_route(self.path), failure_detail(exc))
                self.respond_json(404, {"error": "没有可读取的研究复盘"})
            else:
                self.respond_json(200, report)

        def do_GET(self):
            if self.headers.get("Host") != f"127.0.0.1:{port}":
                self.send_error(403)
                return
            url = urlsplit(self.path)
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
            if url.path == "/api/data-profiles" or (
                    url.path == "/api/data-profiles/structure" and parse_qs(url.query).get("kind")
                    in (["family_members"], ["dataset_profile"], ["scope_dataset_taxonomy"])):
                return self._get_data_profiles(url)
            if url.path in {"/api/simulation-results", "/api/prestudy-results"}:
                return self._get_simulation_results(url)
            if url.path == "/api/alpha-results":
                return self._get_alpha_results(url)
            if url.path == "/api/evaluations":
                return self._get_evaluations(url)
            if url.path in {
                "/api/catalog/settings",
                "/api/catalog/datasets",
                "/api/catalog/fields",
                "/api/data-profiles/structure",
                "/api/data-profiles/members",
                "/api/data-profiles/graph",
                "/api/intelligence/history",
                "/api/research-intelligence/directions",
                "/api/research-intelligence/assets",
                "/api/slots",
            }:
                return self._get_catalog_or_intelligence(url)
            if url.path in {"/api/tasks", "/api/campaigns", "/api/runtime-history"} and (url.query or url.path != "/api/tasks"):
                try:
                    query = parse_qs(url.query, keep_blank_values=True, strict_parsing=True)
                    allowed = {"page", "page_size", "q", "direction"} | ({"kind", "view"} if url.path == "/api/tasks" else {"task_id", "owner", "kind"} if url.path == "/api/runtime-history" else {"task_id", "owner"})
                    if set(query) - allowed or any(len(v) != 1 for v in query.values()):
                        raise ValueError("任务列表查询参数无效")
                    params = {k: v[0] for k, v in query.items()}
                    for key in ("page", "page_size"):
                        if key in params:
                            params[key] = int(params[key])
                    params.setdefault("page", 1)
                    if url.path == "/api/tasks":
                        report = workspace.snapshot(**params)
                    else:
                        with workspace.read_queries() as queries:
                            report = (queries.runtime_history(**params) if url.path == "/api/runtime-history"
                                      else queries.campaign_history(**params))
                except ValueError:
                    self.respond_json(400, {"error": "任务列表查询参数无效"})
                except (OSError, KeyError, TypeError, RuntimeError) as exc:
                    logger.error("HTTP 操作失败 route=%s error=%s", _log_route(self.path), failure_detail(exc))
                    self.respond_json(503, {"error": "任务列表暂不可读取"})
                else:
                    self.respond_json(200, report)
                return
            if self.path == "/api/tasks":
                try:
                    self.respond_json(200, workspace.snapshot())
                except (OSError, ValueError, RuntimeError) as exc:
                    logger.error("HTTP 操作失败 route=%s error=%s", _log_route(self.path), failure_detail(exc))
                    self.respond_json(503, {"error": "任务状态不可读取"})
                return
            if self.path.startswith("/api/tasks/"):
                try:
                    _, _, _, task_id, action = self.path.split("/")
                    if action not in {"status", "events", "detail"}:
                        raise ValueError("任务接口不可用")
                    with workspace.read_queries() as queries:
                        result = (
                            queries.task(task_id)
                            if action == "status"
                            else queries.task_view(task_id, workspace.queue())
                            if action == "detail"
                            else {"events": queries.events(task_id)}
                        )
                    self.respond_json(200, result)
                except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
                    logger.error("HTTP 操作失败 route=%s error=%s", _log_route(self.path), failure_detail(exc))
                    self.respond_json(404, {"error": "任务记录不可读取"})
                return
            if url.path == "/api/launches" and url.query:
                try:
                    query = parse_qs(url.query, keep_blank_values=True, strict_parsing=True)
                    if set(query) - {"page", "page_size", "q"} or any(len(v) != 1 for v in query.values()):
                        raise ValueError("启动历史查询参数无效")
                    params = {k: v[0] for k, v in query.items()}
                    for key in ("page", "page_size"):
                        if key in params:
                            params[key] = int(params[key])
                    with workspace.read_queries() as queries:
                        report = queries.launch_history(active=workspace.queue()["active"], **params)
                except ValueError:
                    self.respond_json(400, {"error": "启动历史查询参数无效"})
                except (OSError, KeyError, TypeError, RuntimeError) as exc:
                    logger.error("HTTP 操作失败 route=%s error=%s", _log_route(self.path), failure_detail(exc))
                    self.respond_json(503, {"error": "启动历史暂不可读取"})
                else:
                    self.respond_json(200, report)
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
                except (OSError, ValueError, KeyError, TypeError) as exc:
                    logger.error("HTTP 操作失败 route=%s error=%s", _log_route(self.path), failure_detail(exc))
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
                    report = record_page(root, **params)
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
                    payload = load_workbench_records(root)
                    self.respond_json(200, payload, etag=workbench_revision(payload))
                except (OSError, ValueError) as exc:
                    logger.error("HTTP 操作失败 route=%s error=%s", _log_route(self.path), failure_detail(exc))
                    self.respond_json(503, {"error": "项目工作台记录不可读取"})
                return
            url = urlsplit(self.path)
            if url.path == "/api/campaign-detail":
                return self._get_campaign_detail(url)
            if url.path == "/api/research-summary":
                return self._get_research_summary(url)
            if url.path != "/api/status":
                self.send_error(404)
                return
            try:
                query = parse_qs(url.query, keep_blank_values=True, strict_parsing=True)
                if set(query) - {"view"} or any(len(v) != 1 for v in query.values()):
                    raise ValueError("状态视图参数无效")
                view = query.get("view", ["full"])[0]
                if view not in {"full", "policy", "overview"}:
                    raise ValueError("状态视图无效")
            except ValueError:
                self.respond_json(400, {"error": "状态视图参数无效"})
                return
            try:
                with workspace.read_queries() as queries:
                    report = queries.workspace_view(view, config=research_config_path(agent_args, root))
                payload = json.dumps(report, ensure_ascii=False).encode("utf-8")
            except (
                OSError,
                ValueError,
                TypeError,
                KeyError,
                subprocess.SubprocessError,
            ) as exc:
                logger.error("HTTP 状态查询失败 error=%s", failure_detail(exc))
                self.respond_json(503, {"error": "Agent status unavailable"})
                return
            self.respond(200, "application/json; charset=utf-8", payload)

    Handler.workspace_resources = workspace
    return Handler
