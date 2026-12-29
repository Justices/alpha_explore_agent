"""Resolve server-side workspaces through authenticated BRAIN sessions."""
from datetime import datetime, timezone
from secrets import token_urlsafe
from threading import RLock
from typing import Protocol

from alpha_research.integrations.brain.client import AuthenticationError, BrainHttpClient
from alpha_research.integrations.brain.common import PlatformError


class LoginStore(Protocol):
    def read(self) -> dict | None: ...
    def save(self, record: dict) -> None: ...
    def clear(self) -> None: ...


class LoginError(Exception):
    def __init__(self, status, code, message):
        super().__init__(message)
        self.status, self.code = status, code


class BrainLogin:
    def __init__(self, store: LoginStore | None, workspace, clock, lifetime):
        self.store, self.workspace = store, workspace
        self.clock, self.lifetime = clock, lifetime
        self._lock = RLock()
        self._sessions = {}

    def _session(self, token):
        now = self.clock()
        for key in [k for k, (expire, _, _, _) in self._sessions.items() if expire <= now]:
            del self._sessions[key]
        return self._sessions.get(token)

    def status(self, token):
        with self._lock:
            session = self._session(token)
            return {"source": "system_vault" if self.store else "browser_session",
                    "saved": bool(self.store and self.store.read()),
                    "file_available": self.workspace.configured_credentials_available(),
                    "configured": bool(session), "authentication_verified": bool(session),
                    **({"pending_scope": session[2].pending_scope, "workspace_revision": session[3]} if session else {}),
                    "verified_at": session[1] if session else None, "account_ready": bool(session)}

    def _resolve(self, request):
        if self.store and request == {"source": "saved"}:
            saved = self.store.read()
            if not saved:
                raise LoginError(409, "NO_SAVED_LOGIN", "本机没有已保存的凭证。")
            return saved
        if self.store and request == {"source": "config_file"}:
            try:
                return BrainHttpClient.configured_credentials()
            except PlatformError:
                raise LoginError(409, "NO_CONFIG_LOGIN", "启动环境中的 BRAIN 凭证文件不可用。") from None
        if (not isinstance(request, dict) or set(request) != {"username", "password"}
                or not all(isinstance(v, str) and v.strip() for v in request.values())):
            raise LoginError(400, "INVALID_LOGIN", "请输入 BRAIN 邮箱和密码。")
        return {"username": request["username"].strip(), "password": request["password"]}

    def login(self, request, previous):
        with self._lock:
            self._sessions.pop(previous, None)
            record = self._resolve(request)
            try:
                workspace = self.workspace.authenticated(record)
            except AuthenticationError as exc:
                if exc.status in (401, 403):
                    raise LoginError(401, "LOGIN_REJECTED", "BRAIN 未通过认证，请核对凭证或平台验证要求。") from None
                if exc.status == 429:
                    raise LoginError(429, "LOGIN_THROTTLED", "BRAIN 登录限流，请稍后重试。") from None
                raise LoginError(503, "LOGIN_UNAVAILABLE", "BRAIN 登录暂不可用。") from None
            except (PlatformError, ValueError):
                raise LoginError(503, "LOGIN_UNAVAILABLE", "无法核验 BRAIN 登录身份，请检查网络或稍后重试。") from None
            if self.store and request != {"source": "saved"}:
                self.store.save(record)
            token = token_urlsafe(32)
            checked_at = datetime.now(timezone.utc).isoformat(timespec="microseconds")
            self._sessions[token] = (self.clock() + self.lifetime, checked_at, workspace, token_urlsafe(24))
            return self.status(token), token

    def active_workspace(self, token, *, expected=None, require=False):
        with self._lock:
            session = self._session(token)
            if session is None:
                raise LoginError(401, "LOGIN_REQUIRED", "请先在系统管理的运行配置中登录 BRAIN。")
            verify_workspace(session[3], expected, require=require)
            return session[2]

    def forget(self, request, token):
        if request != {}:
            raise LoginError(400, "INVALID_REQUEST", "清除凭证不接受参数。")
        with self._lock:
            self._sessions.pop(token, None)
            if self.store:
                self.store.clear()
            return self.status(None)


def verify_workspace(revision, expected, *, require):
    if not expected and require:
        raise LoginError(428, "WORKSPACE_REQUIRED", "请重新加载工作台，核对账号后再确认操作。")
    if expected and expected != revision:
        raise LoginError(409, "WORKSPACE_CHANGED", "工作区或登录已变化。请刷新并重新确认，原操作不会自动重试。")
