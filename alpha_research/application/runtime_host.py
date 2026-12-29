"""Own the account HTTP session and the database-bound service lifetime."""

from contextlib import ExitStack

from alpha_research.application.task_composition import control_service, database_application, observation_service, disposition_service
from alpha_research.application.database import ResearchDatabases
from alpha_research.integrations.brain.runtime.database_account import DatabaseAccount


class ResearchServiceHost:
    def __init__(self, *, arguments=(), transport=None, environment=None, databases=None, account=None, **_):
        self.arguments, self.environment = arguments, environment
        self._databases = databases
        self._local = None
        self.account = transport.account if transport else account
        self._authenticated = account is not None
        self._resources = ExitStack()
        self.application = None

    def _local_services(self):
        if self._databases is not None:
            return self._databases
        if self._local is None:
            self._local = ResearchDatabases(self.environment)
        return self._local

    def controls(self):
        if self.application is not None:
            return self.application.supervisor.controls
        return control_service(self._local_services())

    def observer(self):
        return observation_service(self._local_services(), self.account)

    def dispositions(self):
        return disposition_service(self._local_services())

    def open(self, credentials=None):
        if self.application is None:
            with ExitStack() as stack:
                if self.account is None:
                    account = DatabaseAccount(credentials=credentials, environment=self.environment)
                    stack.callback(self._release, account.close)
                else:
                    account = self.account
                if credentials is not None:
                    account.verify_identity(credentials)
                self.application = stack.enter_context(database_application(
                    self.arguments, runtime=account, databases=self._databases,
                    environment=self.environment if self._databases is None else None))
                if self._authenticated or credentials is not None:
                    self.application.supervisor.monitor()
                self.account = account
                self._resources = stack.pop_all()
        elif credentials is not None:
            self.account.verify_identity(credentials)
            self.application.supervisor.monitor()
        return self.application

    def replace_credentials(self, credentials):
        if self.account is not None:
            self.account.verify_identity(credentials)
            self.account.replace_credentials(credentials)

    def _release(self, callback):
        if self.application is None:
            callback()
        else:
            self.application.supervisor.after_drain(callback)

    def close(self, *, release=None):
        try:
            self._resources.close()
        finally:
            if release is not None:
                self._release(release)
            if self._local is not None:
                self._release(self._local.close)
                self._local = None
            self.application = None
            self.account = None
            self._authenticated = False

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()
