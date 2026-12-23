"""HTTP and account identity only. PostgreSQL owns capacity, catalogs and receipts."""

import hmac
import os
from threading import Event
from uuid import uuid4

from alpha_research.integrations.brain.client import BrainHttpClient
from alpha_research.integrations.brain.common import PlatformError
from alpha_research.integrations.brain.runtime.catalog import CatalogReader
from alpha_research.integrations.brain.runtime.catalog_maintenance import CatalogMaintenanceService
from alpha_research.integrations.brain.runtime.transport import BrainTransport


class DatabaseAccount:
    def __init__(self, *, credentials=None, environment=None, client=None):
        self._environment = os.environ if environment is None else environment
        self.client = client or BrainHttpClient(credentials=credentials)
        self.transport = BrainTransport(self.client)
        self.runtime_id = uuid4().hex
        self._closing = Event()
        settings = CatalogReader(transport=self.transport)
        self.catalog_maintenance = CatalogMaintenanceService(
            transport=self.transport, account_namespace=self.account_namespace, closing=self._closing, setting_options=settings.setting_options)

    def account_namespace(self):
        try:
            key = bytes.fromhex(self._environment["ALPHA_RESEARCH_DB_ACCOUNT_KEY"])
        except (ValueError, KeyError, TypeError):
            raise PlatformError("Database account key not configured") from None
        if len(key) != 32:
            raise PlatformError("Invalid database account key")
        account = self.client.catalog_account
        namespace = hmac.digest(key, account.encode("utf-8"), "sha256").hex()
        if (self._environment.get("ALPHA_RESEARCH_DB_SOURCE") != "LIVE"
                or self._environment.get("ALPHA_RESEARCH_DB_ORIGIN") != self.transport.origin
                or not hmac.compare_digest(namespace, self._environment.get("ALPHA_RESEARCH_DB_ACCOUNT_NAMESPACE", ""))):
            raise PlatformError("Database account binding mismatch")
        return namespace

    def alpha(self, alpha_id):
        from alpha_research.integrations.brain.common import _component

        self.account_namespace()
        return self.transport.json(self.transport.request("GET", "/alphas/" + _component(alpha_id, "Alpha")))

    def qualification(self, packet, member, limit, peers):
        from datetime import datetime, timezone
        from alpha_research.domain.optimization import source_properties_digest
        from alpha_research.integrations.brain.runtime.audit import AlphaAuditReader
        from alpha_research.qualification.gates import (
            local_self_correlation_state, parse_correlations, ra_correlation_check_state,
        )

        details = packet["readback"]["details"][member]
        state = ra_correlation_check_state(details)
        evidence = {}
        if state in ("pass", "fail"):
            started = datetime.now(timezone.utc).isoformat()
            try:
                current = self.alpha(details["id"])
                audited = ("is", "os", "stage", "status", "classifications")
                if (source_properties_digest(details) == source_properties_digest(current)
                        and all(details.get(key) == current.get(key) for key in audited)):
                    evidence["checked_at"] = started
            except PlatformError:
                pass
        if state != "pass":
            facts = {"expected_pairwise_ids": peers}
            if evidence:
                facts["evidence_refs"] = evidence
            return facts
        self.account_namespace()
        pnls = {}

        def retain(alpha_id, digest, payload):
            pnls[digest] = payload
            return {"alpha_id": alpha_id, "sha256": digest}

        reader = AlphaAuditReader(transport=self.transport, retain_pnl=retain)
        raw = {}
        try:
            if packet["kind"] == "regular":
                args = dict(alpha_id=details["id"], batch_id=packet["batch_id"], self_corr_max=limit,
                            contender_ids=peers)
                local = reader.check_local(args)
                evidence["local_self_correlation"] = local
                if local_self_correlation_state(local, limit) == "pass":
                    raw = reader.check_platform(args)
            else:
                from alpha_research.qualification.comparators import native_comparator_ids

                try:
                    peers = sorted(set(peers) | set(native_comparator_ids(self.submitted(), details["id"], details)))
                except (PlatformError, ValueError):
                    return {"expected_pairwise_ids": peers, "external_pending": ["pairwise_universe_unavailable"]}
                raw = reader.correlations(details["id"], peers)
        except PlatformError:
            evidence["unresolved"] = "CORRELATIONS_UNAVAILABLE"
        parsed = parse_correlations(raw, peers)
        return {"expected_pairwise_ids": peers, "pairwise": parsed.pop("pairwise"), "correlations": parsed,
                "evidence_refs": {**evidence, "pnl": pnls, "platform": raw}}

    def submitted(self):
        self.account_namespace()
        return self.transport.paginate("/users/self/alphas", {"stage": "OS", "order": "-dateSubmitted"})

    def verify_identity(self, credentials):
        if not isinstance(credentials, dict) or credentials.get("username") != self.client.catalog_account:
            raise ValueError("当前工作区已绑定另一个 BRAIN 账号")
        self.account_namespace()

    def replace_credentials(self, credentials):
        self.client.replace_credentials(credentials)

    def is_closing(self):
        return self._closing.is_set()

    def close(self):
        self._closing.set()
        self.client.close()
