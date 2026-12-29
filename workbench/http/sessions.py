"""Bind each request to its originating session and independently scope durable pending input."""

from http.cookies import CookieError, SimpleCookie
from secrets import token_urlsafe
from threading import Lock

from workbench.application.brain_login import BrainLogin, LoginError, verify_workspace

COOKIE_NAME = "alpha_workbench_session"
SESSION_SECONDS = 86400


class BrowserSessions:
    def __init__(self, workspace, port, *, clock, store, file_mode, brain):
        self.workspace = workspace
        self.clock = clock
        self.cookie_name = f"{COOKIE_NAME}_{port}"
        self.service_revision = token_urlsafe(24)
        self.lock = Lock()
        self.sessions = {}
        self.file_mode = file_mode
        self.file_verified = file_mode and brain
        self.login = (BrainLogin(store, workspace, clock, SESSION_SECONDS)
                      if store is not None or (brain and not file_mode) else None)
        if self.file_verified:
            if not workspace.configured_credentials_available():
                raise ValueError("BRAIN_CREDENTIALS_FILE is required for file mode")
            self.workspace = workspace.authenticated(None)

    def token(self, headers):
        try:
            value = SimpleCookie(headers.get("Cookie", "")).get(self.cookie_name)
        except CookieError:
            return None
        return value.value if value else None

    def cookie(self, token):
        return (f"{self.cookie_name}={token}; Max-Age={SESSION_SECONDS if token else 0}; "
                "Path=/api; HttpOnly; SameSite=Strict")

    def legacy(self, token):
        with self.lock:
            now = self.clock()
            for key in [k for k, (expires, _, _) in self.sessions.items() if expires <= now]:
                del self.sessions[key]
            _, credentials, revision = self.sessions.get(token, (0, None, self.service_revision))
            return credentials, revision

    def resolve(self, headers, *, require):
        token = self.token(headers)
        expected = headers.get("X-Expected-Workspace")
        if self.login:
            return self.login.active_workspace(token, expected=expected, require=require), None
        credentials, revision = self.legacy(token)
        verify_workspace(revision, expected, require=require)
        return self.workspace, credentials

    def status(self, token):
        if self.login:
            return self.login.status(token)
        credentials, revision = self.legacy(token)
        return {"configured": (self.workspace.configured_credentials_available() if self.file_mode
                               else credentials is not None),
                "source": "config_file" if self.file_mode else "browser_session",
                "authentication_verified": self.file_verified, "workspace_revision": revision,
                "pending_scope": self.workspace.pending_scope,
                **({"account_ready": True} if self.file_verified else {})}

    def change(self, token, path, request):
        if self.login:
            if path == "/api/credentials" and self.login.store is not None:
                raise LoginError(409, "LOGIN_ROUTE_REQUIRED", "请使用本机登录入口。")
            if path == "/api/credentials/forget":
                return self.login.forget(request, token), self.cookie("")
            result, new_token = self.login.login(request, token)
            return result, self.cookie(new_token)
        if path != "/api/credentials" or self.file_mode:
            raise LoginError(409, "VAULT_DISABLED", "当前启动模式未启用网页凭据管理。")
        if (not isinstance(request, dict) or set(request) != {"username", "password"}
                or not all(isinstance(value, str) and value.strip() for value in request.values())):
            raise ValueError("请输入 BRAIN 用户名和密码")
        self.legacy(token)
        self.workspace.replace_credentials(request)
        self.workspace.open(request)
        new_token = token_urlsafe(32)
        with self.lock:
            self.sessions.pop(token, None)
            self.sessions[new_token] = (self.clock() + SESSION_SECONDS, request, token_urlsafe(24))
        return {"configured": True}, self.cookie(new_token)
