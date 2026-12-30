"""Own a workspace per verified BRAIN subject. Reads never claim a queued task."""

from contextlib import ExitStack, contextmanager
import os
from threading import RLock
from uuid import UUID

from alpha_research.application.database import ResearchDatabases, uses_brain_login
from alpha_research.application.runtime_host import ResearchServiceHost
from alpha_research.integrations.brain.runtime.database_account import DatabaseAccount
from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.state.paths import expand_path
from workbench.application.database import DatabaseWorkbench


def pending_identity(databases, target):
    """One durable key per verified deployment, project, origin and account, independent of login."""
    if not target or not databases.configured:
        return None
    try:
        deployment = str(UUID(str(target)))
    except ValueError:
        return None
    binding = databases.binding
    return fingerprint_json({"deployment": deployment, "project": binding.project_key,
                             "source": binding.source_type, "origin": binding.origin,
                             "account": binding.account_namespace})


class WorkbenchWorkspace:
    def __init__(self, *, arguments, transport=None, account=None, environment=None):
        self.arguments = arguments
        self._environment = dict(os.environ) if environment is None else environment
        self._account = account
        self._children = {}
        self._databases = (ResearchDatabases.for_brain(account, self._environment, warm_readers=True) if account is not None
                           else ResearchDatabases(self._environment))
        self.pending_scope = (pending_identity(self._databases, self._environment.get("ALPHA_RESEARCH_DB_TARGET"))
                              if account is not None or not uses_brain_login(self._environment) else None)
        self.database = DatabaseWorkbench(databases=self._databases)
        self._host = ResearchServiceHost(arguments=arguments, transport=transport,
                                         environment=self._environment, databases=self._databases, account=account)
        self._lock = RLock()
        self._closed = False

    def configured_credentials_available(self):
        if self._account is not None:
            return True
        source = os.environ.get("BRAIN_CREDENTIALS_FILE")
        return bool(source and expand_path(source).is_file())

    def authenticated(self, credentials):
        """Only a fresh platform authentication may select a child, even on a cache hit."""
        account = DatabaseAccount(credentials=credentials)
        try:
            namespace = account.account_namespace()
            with self._lock:
                if self._closed:
                    raise RuntimeError("工作台已关闭")
                existing = self._children.get(namespace)
                if existing is not None:
                    if credentials is not None:
                        existing._account.renew_login(account)
                    return existing
                child = WorkbenchWorkspace(arguments=self.arguments, account=account, environment=self._environment)
                self._children[namespace] = child
                account = None  # The child owns the authenticated connection pool.
                return child
        finally:
            if account is not None:
                account.close()

    @contextmanager
    def controls(self):
        # A cold stop must not race creation of a local holder for the same generation.
        with self._lock:
            if self._closed:
                raise RuntimeError("工作台已关闭")
            controls = self._host.controls()
            if self._host.application is None:
                yield controls
                return
        yield controls

    def observer(self):
        with self._lock:
            if self._closed:
                raise RuntimeError("工作台已关闭")
            return self._host.observer()

    def dispositions(self):
        with self._lock:
            if self._closed:
                raise RuntimeError("工作台已关闭")
            return self._host.dispositions()

    def open(self, credentials=None):
        with self._lock:
            if self._closed:
                raise RuntimeError("工作台已关闭")
            return self._host.open(credentials)

    def replace_credentials(self, credentials):
        with self._lock:
            self._host.replace_credentials(credentials)

    def close(self):
        with self._lock:
            if self._closed:
                return
            self._closed = True
            with ExitStack() as cleanup:
                cleanup.callback(self._host.close, release=self._release)
                for child in self._children.values():
                    cleanup.callback(child.close)
                self._children.clear()

    def _release(self):
        try:
            self._databases.close()
        finally:
            if self._account is not None:
                self._account.close()
