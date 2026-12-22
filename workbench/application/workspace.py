"""One project binding. Read requests never start an account or claim a queued task."""

import os
from threading import RLock

from alpha_research.application.runtime_host import ResearchServiceHost
from alpha_research.state.paths import expand_path
from workbench.application.database import DatabaseWorkbench


class WorkbenchWorkspace:
    def __init__(self, *, arguments, transport=None):
        self.arguments = arguments
        self.database = DatabaseWorkbench()
        self._host = ResearchServiceHost(arguments=arguments, transport=transport,
                                         environment=dict(os.environ))
        self._lock = RLock()
        self._closed = False

    @staticmethod
    def configured_credentials_available():
        source = os.environ.get("BRAIN_CREDENTIALS_FILE")
        return bool(source and expand_path(source).is_file())

    def open(self, credentials=None):
        with self._lock:
            if self._closed:
                raise RuntimeError("工作台已关闭")
            app = self._host.open(credentials)
            if credentials is not None:
                if credentials["username"] != self._host.account.client.catalog_account:
                    raise ValueError("当前工作区已绑定另一个 BRAIN 账号")
                self._host.account.account_namespace()
            return app

    def replace_credentials(self, credentials):
        with self._lock:
            if self._host.account is not None:
                if credentials["username"] != self._host.account.client.catalog_account:
                    raise ValueError("账号与数据库绑定不一致")
                self._host.account.replace_credentials(credentials)

    def close(self):
        with self._lock:
            self._closed = True
            try:
                self._host.close()
            finally:
                self.database.close()
