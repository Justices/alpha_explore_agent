"""Runtime owns the one-time send. No network call runs inside a storage transaction."""

import requests

from alpha_research.domain.inline_secrets import refuse_inline_secrets
from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.knowledge.field_probe_cache import probe_identity
from alpha_research.state.fingerprint import fingerprint_json

from alpha_research.integrations.brain.common import PlatformError, PlatformNetworkError
from alpha_research.integrations.brain.runtime.evidence import simulation_path
from alpha_research.integrations.brain.runtime.group_receipts import observation, readback, verified_tags
from alpha_research.integrations.brain.runtime.group_validation import checked_group


class DatabaseGroups:
    def __init__(self, store, runtime, binding, *, transport, account_namespace):
        self._transport = transport
        self._account_namespace = account_namespace
        self._store = store
        self._runtime = runtime
        self._binding = binding
        self._check_account()

    def _check_account(self):
        if (self._binding.source_type != "LIVE"
                or self._binding.account_namespace != self._account_namespace()
                or self._binding.origin != self._transport.origin):
            raise PlatformError("Wrong Runtime account")

    def context(self, grant, batch):
        return self._store.context(grant, batch)

    def publish(self, grant, batch, *, group_key, settings, variants, diagnostic=False, branch_id=None):
        context = self._store.context(grant, batch)
        group = checked_group(context, batch, group_key, settings, variants,
                              diagnostic=diagnostic, branch_id=branch_id)
        return self._store.publish(grant, group)

    def claim_probe(self, grant, batch, *, field_id, probe, settings, ttl_days=7):
        context = self._store.context(grant, batch)
        field = next((f for f in context["fields"] if f["id"] == field_id), None)
        if field is None or type(ttl_days) is not int or not 1 <= ttl_days <= 365:
            raise ValueError("Invalid probe scope or lifetime")
        refuse_inline_secrets((settings, probe))
        identity = probe_identity(account=self._binding.account_namespace, dataset=context["dataset_id"],
                                  field=field, scope=settings, probe=probe, settings=settings,
                                  operator_catalog=context["operators"], shared_scope=True)
        doc = {k: probe.get(k) for k in ("dimension", "parameter", "adapter", "expression",
                                         "method", "window_key", "unit_name", "sample_key")}
        if doc["adapter"] is None and field["type"] == "MATRIX":
            doc["adapter"] = "matrix"
        doc.update(parameters=probe.get("parameters", {}), field_id=field_id, settings_sha=fingerprint_json(settings),
                   operator_sha=identity["operator_definitions_sha256"], ttl_days=ttl_days)
        return self._store.claim_probe(grant, batch, fingerprint_json(identity), identity["field_definition_sha256"], doc)

    def close_probe(self, observation_id, *, failure=None):
        return self._store.close_probe(observation_id, failure)

    def prepare(self, grant, batch, packet):
        return self._store.change(grant, packet, batch["dispatch_id"], "prepare")

    def charge(self, grant, batch, packet):
        return self._store.change(grant, packet, batch["dispatch_id"], "charge")

    def close_unsent(self, grant, batch, packet, *, action, reason):
        if action not in {"cancel", "block", "skip"}:
            raise ValueError("Invalid pre-submission outcome")
        return self._store.change(grant, packet, batch["dispatch_id"], action, reason)

    def submit(self, grant, packet, *, retry_attempt=None):
        self._check_account()
        if self._runtime.is_closing():
            raise PlatformError("Runtime closing")
        attempt = self._store.admit(grant, packet, retry_attempt, self._runtime.runtime_id)
        if self._runtime.is_closing():
            return self.close_unmarked(grant, attempt)
        try:
            marked = self._store.mark(grant, attempt, self._runtime.runtime_id)
        except TaskStorageError as error:
            if error.sqlstate != "23514":
                raise
            return self.close_unmarked(grant, attempt)
        try:
            response = self._transport.request("POST", "/simulations", json=marked["payload"],
                                                       retry_stop=lambda: True)
        except PlatformNetworkError as exc:
            if isinstance(exc.__cause__, requests.ConnectTimeout):
                return self._store.unsent(grant, marked, "connect_timeout_v1")
            return self._store.receipt(marked, unknown=True)
        except (PlatformError, AttributeError, ValueError):
            return self._store.receipt(marked, unknown=True)
        return self.collect(grant, marked, response)

    def close_unmarked(self, grant, attempt):
        """The original lease holder may account for a crash before the committed send marker."""
        self._check_account()
        if attempt["attempt_status"] != "SUBMITTING" or attempt["marker_id"] is not None:
            raise PlatformError("Only an unmarked attempt can be closed locally")
        return self._store.unsent(grant, attempt, "submission_gate_v1")

    def collect(self, grant, attempt, response):
        """Attach a late acknowledgement to its original attempt without granting a POST."""
        self._check_account()
        try:
            location = simulation_path(response.headers.get("Location"))
        except (AttributeError, ValueError, PlatformError):
            location = None
        if not location or getattr(response, "status_code", None) not in (200, 201, 202):
            return self._store.receipt(attempt, unknown=True)
        self._store.retain_ack(grant, attempt, location, response.status_code)
        return self._store.receipt(attempt)

    def read(self, research_id, group_key):
        return self._store.read(research_id, group_key)

    def reconcile(self, research_id, group_key):
        """Only poll the sealed original location. Never synthesize a send permission."""
        self._check_account()
        transport = self._transport
        packet = self.read(research_id, group_key)
        if packet["marker_id"] and packet["attempt_status"] in ("SUBMITTING", "UNKNOWN") and not packet["location"]:
            attached = self._store.receipt(packet)
            if attached["location"]:
                packet = self.read(research_id, group_key)
        if packet["attempt_status"] == "SUBMITTED" and packet["location"]:
            seen = observation(transport, packet)
            if seen is None:
                return packet
            self._store.settle(packet, seen)
            packet = self.read(research_id, group_key)
        if packet["attempt_status"] == "COMPLETE" and packet["status"] == "RESPONSE_RECEIVED":
            self._store.readback(packet, readback(transport, packet))
            packet = self.read(research_id, group_key)
        return packet

    def verify_tags(self, research_id, group_key):
        self._check_account()
        packet = self.read(research_id, group_key)
        if packet["status"] != "READ_BACK":
            raise PlatformError("Tags require full readback")
        group = packet["group"]
        for item, row in zip(group["members"], packet["results"], strict=True):
            if item["payload"]["type"] == "REGULAR" and not row["tag_receipt_id"]:
                receipt = verified_tags(self._transport, group, item, row["alpha_id"])
                self._store.tag(packet, receipt)
        return self.read(research_id, group_key)
