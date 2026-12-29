"""HTTP and account identity only. PostgreSQL owns capacity, catalogs and receipts."""

from threading import Event, Lock
from uuid import uuid4

from alpha_research.integrations.brain.client import BrainHttpClient
from alpha_research.integrations.brain.runtime.acknowledgements import Acknowledgements
from alpha_research.integrations.brain.runtime.catalog import CatalogReader
from alpha_research.integrations.brain.runtime.catalog_maintenance import CatalogMaintenanceService
from alpha_research.integrations.brain.runtime.transport import BrainTransport
from alpha_research.state.fingerprint import fingerprint_json


class DatabaseAccount:
    def __init__(self, *, credentials=None, environment=None, client=None):
        self._identity_lock = Lock()
        self._namespace = None
        self.client = client or BrainHttpClient(credentials=credentials)
        self.transport = BrainTransport(self.client)
        self.runtime_id = uuid4().hex
        self.acknowledgements = Acknowledgements()
        self._closing = Event()
        settings = CatalogReader(transport=self.transport)
        self.catalog_maintenance = CatalogMaintenanceService(
            transport=self.transport, account_namespace=self.account_namespace, closing=self._closing, setting_options=settings.setting_options)

    def account_namespace(self):
        """Resolve the authenticated subject once, independent of the client's files."""
        with self._identity_lock:
            if self._namespace is None:
                subject = self.client.verify_login()
                self._namespace = fingerprint_json({"origin": self.origin, "brain_user_id": subject})
            return self._namespace

    @property
    def origin(self):
        return self.transport.origin

    def alpha(self, alpha_id):
        from alpha_research.integrations.brain.common import path_component

        self.account_namespace()
        return self.transport.json(self.transport.request("GET", "/alphas/" + path_component(alpha_id, "Alpha")))

    def qualification(self, packet, member, limit, peers, *, active=lambda: None):
        from datetime import datetime, timezone
        from alpha_research.integrations.brain.runtime.audit import AlphaAuditReader
        from alpha_research.qualification.collection import collect_round

        pnls = {}

        def retain(alpha_id, digest, payload):
            pnls[digest] = payload
            return {"alpha_id": alpha_id, "sha256": digest}

        reader = AlphaAuditReader(transport=self.transport, retain_pnl=retain)
        return collect_round(packet, member, limit, peers, alpha=self.alpha, submitted=self.submitted,
                             reader=reader, now=lambda: datetime.now(timezone.utc).isoformat(),
                             active=active, retain=pnls)

    def submitted(self):
        self.account_namespace()
        return self.transport.paginate("/users/self/alphas", {"stage": "OS", "order": "-dateSubmitted"})

    def verify_identity(self, credentials):
        if not isinstance(credentials, dict) or credentials.get("username") != self.client.catalog_account:
            raise ValueError("当前工作区已绑定另一个 BRAIN 账号")
        self.account_namespace()

    def replace_credentials(self, credentials):
        self.client.replace_credentials(credentials)

    def renew_login(self, verified):
        self.client.renew_login(verified.client)

    def is_closing(self):
        return self._closing.is_set()

    def close(self):
        self._closing.set()
        self.client.close()
