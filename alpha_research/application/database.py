"""Bind the research roles to one immutable deployment snapshot per service."""

from contextlib import closing, nullcontext
from functools import cached_property
import os
from threading import Lock

from alpha_research.domain.catalog_storage import CatalogBinding, CatalogStorageError
from alpha_research.state.postgresql.roles import RESEARCH_ROLES
from alpha_research.state.postgresql.transactions import RoleTarget, Transactions, open_brain_workspace, verify_roles


_IDENTITY = ("PROJECT", "ORIGIN", "ACCOUNT_NAMESPACE", "SOURCE")


def uses_brain_login(environment=None):
    config = os.environ if environment is None else environment
    return (config.get("ALPHA_RESEARCH_DB_SOURCE") == "LIVE"
            and config.get("ALPHA_RESEARCH_DB_ORIGIN") == "https://api.worldquantbrain.com")


class ResearchDatabases:
    """Own each role once. Borrowers may start transactions, never close the shared pools."""

    @classmethod
    def for_brain(cls, account, environment=None, *, warm_readers=False):
        """Resolve the workspace using only the authenticated platform identity."""
        config = dict(os.environ if environment is None else environment)
        base = config.get("ALPHA_RESEARCH_DB_PROJECT")
        if not base or not uses_brain_login(config) or config.get("ALPHA_RESEARCH_DB_ORIGIN") != account.origin:
            raise CatalogStorageError("DATABASE_NOT_CONFIGURED")
        service = cls(config)
        if not service.available("SUPERVISOR"):
            raise CatalogStorageError("DATABASE_NOT_CONFIGURED")
        service.preflight()
        namespace = account.account_namespace()
        project = open_brain_workspace(
            config.get("ALPHA_RESEARCH_DB_SUPERVISOR_DSN"), base.partition("/brain/")[0], namespace,
            target=RoleTarget.configured(service._deployment, "SUPERVISOR"))
        service._identity = (project, account.origin, namespace, "LIVE")
        if warm_readers:
            # Only authenticated, long-lived workspaces keep their two read
            # roles ready. No writer is added to the pool by this step.
            try:
                for role in ("TASK_READ", "READ"):
                    if service.available(role):
                        service._roles[role] = service._new_role(role, keep_ready=True)
            except Exception:
                service.close()
                raise
        return service

    def __init__(self, environment=None, *, roles=RESEARCH_ROLES):
        config = os.environ if environment is None else environment
        self._deployment = config.get("ALPHA_RESEARCH_DB_TARGET")
        self._verified = False
        self._identity = tuple(config.get("ALPHA_RESEARCH_DB_" + key) for key in _IDENTITY)
        self._dsns = {role: config.get(f"ALPHA_RESEARCH_DB_{role}_DSN")
                      for role in roles if role in RESEARCH_ROLES}
        self._roles = {}
        self._lock = Lock()
        self._pid = os.getpid()
        self._closed = False

    @cached_property
    def binding(self):
        if not self.configured:
            raise CatalogStorageError("DATABASE_NOT_CONFIGURED")
        binding = CatalogBinding(*self._identity)
        if (binding.source_type == "LIVE" and binding.origin == "https://api.worldquantbrain.com"
                and not binding.project_key.endswith("/brain/" + binding.account_namespace)):
            raise CatalogStorageError("CATALOG_BINDING_MISMATCH")
        return binding

    @property
    def configured(self):
        return None not in self._identity

    def available(self, role):
        return bool(self._dsns.get(role))

    def preflight(self):
        with self._lock:
            if self._closed or self._pid != os.getpid():
                raise CatalogStorageError("DATABASE_UNAVAILABLE")
            if not self._verified:
                verify_roles(self._dsns, self._deployment)
                self._verified = True

    def _new_role(self, role, *, keep_ready=False):
        return Transactions(self._dsns[role], self.binding, keep_ready=keep_ready,
                            target=RoleTarget.configured(self._deployment, role))

    def role(self, role):
        if self._pid != os.getpid():
            raise CatalogStorageError("DATABASE_PROCESS_CHANGED")
        with self._lock:
            if self._closed:
                raise CatalogStorageError("DATABASE_UNAVAILABLE")
            if role not in self._roles:
                if not self.available(role):
                    raise CatalogStorageError("DATABASE_NOT_CONFIGURED")
                self._roles[role] = self._new_role(role)
            return self._roles[role]

    def close(self):
        if self._pid != os.getpid():
            return
        with self._lock:
            self._closed = True
            roles, self._roles = self._roles, {}
            self._dsns.clear()
        for database in roles.values():
            database.close()


def database_scope(environment=None, databases=None):
    """A short-lived command owns its pools. A hosted use case borrows them."""
    if databases is not None:
        if environment is not None:
            raise ValueError("Ambiguous database binding")
        return nullcontext(databases)
    return closing(ResearchDatabases(environment))


def open_database(role, environment):
    """Open a single standalone role. The caller owns the returned transaction source."""
    resources = ResearchDatabases(environment, roles=(role,))
    return resources.binding, resources.role(role)
