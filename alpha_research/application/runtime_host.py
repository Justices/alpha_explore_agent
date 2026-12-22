"""Own the account HTTP session and the database-bound service lifetime."""

from contextlib import ExitStack

from alpha_research.application.task_composition import database_application
from alpha_research.integrations.brain.runtime.database_account import DatabaseAccount


class ResearchServiceHost:
    def __init__(self, *, arguments=(), transport=None, environment=None, **_):
        self.arguments, self.environment = arguments, environment
        self.account = transport.account if transport else None
        self._resources = ExitStack()
        self.application = None

    def open(self, credentials=None):
        if self.application is None:
            with ExitStack() as stack:
                if self.account is None:
                    account = DatabaseAccount(credentials=credentials, environment=self.environment)
                    stack.callback(account.close)
                else:
                    account = self.account
                if credentials is not None:
                    account.verify_identity(credentials)
                self.application = stack.enter_context(database_application(
                    self.arguments, runtime=account, environment=self.environment))
                self.account = account
                self._resources = stack.pop_all()
        elif credentials is not None:
            self.account.verify_identity(credentials)
        return self.application

    def replace_credentials(self, credentials):
        if self.account is not None:
            self.account.verify_identity(credentials)
            self.account.replace_credentials(credentials)

    def close(self):
        self._resources.close()
        self.application = None
        self.account = None

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()
