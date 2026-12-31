"""Runtime owns the one-time send. No network call runs inside a storage transaction."""

from alpha_research.domain.inline_secrets import refuse_inline_secrets
from alpha_research.domain.field_probe_policy import DEFAULT_DIAGNOSTIC_POLICY, valid_probe_ttl
from alpha_research.domain.platform_failures import simulation_failure_code
from alpha_research.domain.task_execution import TaskStorageError, current_revision
from alpha_research.knowledge.field_probe_cache import probe_condition
from alpha_research.simulation.members import associate_results

from alpha_research.integrations.brain.common import PlatformError
from alpha_research.integrations.brain.runtime.evidence import simulation_path
from alpha_research.integrations.brain.runtime.group_receipts import observation, readback, verified_tags
from alpha_research.integrations.brain.runtime.group_validation import checked_group


class DatabaseGroups:
    def __init__(self, store, runtime, binding, *, transport, account_namespace, approve_submission=None,
                 tags=None, revoked=None, handoff=None, acknowledgements=None):
        self._transport = transport
        self._account_namespace = account_namespace
        self._store = store
        self._runtime = runtime
        self._binding = binding
        self._approve_submission = approve_submission
        self._tags = tags
        self._revoked = revoked
        self._handoff = handoff
        self._acknowledgements = acknowledgements
        if self._binding.source_type != "LIVE" or self._binding.origin != self._transport.origin:
            raise PlatformError("Wrong Runtime origin")

    def _delivery_closed(self):
        return (self._runtime.is_closing() or (self._revoked is not None and self._revoked())
                or (self._acknowledgements is not None and self._acknowledgements.blocked()))

    def _check_account(self):
        if (self._binding.account_namespace != self._account_namespace()
                or self._binding.origin != self._transport.origin):
            raise PlatformError("Wrong Runtime account")

    def context(self, grant, batch):
        return self._store.context(grant, batch)

    def publish(self, grant, batch, *, group_key, settings, variants, diagnostic=False, branch_id=None):
        context = self._store.context(grant, batch)
        group = checked_group(context, batch, group_key, settings, variants,
                              diagnostic=diagnostic, branch_id=branch_id)
        return self._store.publish(grant, group)

    def claim_probe(self, grant, batch, *, field_id, probe, settings, ttl_days=DEFAULT_DIAGNOSTIC_POLICY["ttl_days"]):
        context = self._store.context(grant, batch)
        field = next((f for f in context["fields"] if f["id"] == field_id), None)
        if field is None or not valid_probe_ttl(ttl_days):
            raise ValueError("Invalid probe scope or lifetime")
        refuse_inline_secrets((settings, probe))
        condition = probe_condition(account=self._binding.account_namespace, dataset=context["dataset_id"],
                                    field=field, probe=probe, settings=settings, operators=context["operators"],
                                    ttl_days=ttl_days)
        return self._store.claim_probe(grant, batch, *condition)

    def close_probe(self, observation_id, *, failure=None):
        return self._store.close_probe(observation_id, failure)

    def prepare(self, grant, batch, packet):
        return self._store.change(grant, packet, batch["dispatch_id"], "prepare")

    def charge(self, grant, batch, packet):
        return self._store.change(grant, packet, batch["dispatch_id"], "charge")

    def cancel_duplicate(self, grant, batch, packet):
        return self._store.change(grant, packet, batch["dispatch_id"], "history_duplicate")

    def require_delivery(self):
        if (self._approve_submission is None or self._revoked is None or self._handoff is None
                or self._acknowledgements is None):
            raise TaskStorageError("SUBMISSION_NOT_AUTHORIZED")
        if self._acknowledgements.blocked():
            raise TaskStorageError("TRANSPORT_RECONCILIATION_REQUIRED")
        if self._runtime.is_closing() or self._revoked():
            raise TaskStorageError("TASK_STOPPED")

    def submit(self, grant, packet, *, retry_attempt=None):
        self.require_delivery()
        self._check_account()
        with self._transport.verified(self._binding.account_namespace, self._delivery_closed,
                                      login=True, handoff=self._handoff) as channel:
            return self._submit(channel, grant, packet, retry_attempt)

    def _submit(self, channel, grant, packet, retry_attempt):
        channel.validate()
        attempt = self._store.admit(grant, packet, retry_attempt, self._runtime.runtime_id)
        try:
            body, binding = channel.prepare(attempt)
        except PlatformError:
            return self.close_unmarked(grant, attempt)
        try:
            marked = self._store.mark(grant, dict(attempt, binding=binding),
                                      self._runtime.runtime_id, self._approve_submission)
        except TaskStorageError as error:
            if error.code == "SUBMISSION_BLOCKED":
                return self.close_unmarked(grant, attempt)
            raise
        try:
            response, unconnected = channel.post(body, marked)
        except (PlatformError, AttributeError, ValueError):
            return self._store.receipt(marked, unknown=True)
        if unconnected is not None:
            return self._store.unsent(grant, marked, unconnected)
        return self._collect(grant, marked, response, from_transport=True)

    def close_unmarked(self, grant, attempt):
        """The original lease holder may account for a crash before the committed send marker."""
        self._check_account()
        if attempt["attempt_status"] != "SUBMITTING" or attempt["marker_id"] is not None:
            raise PlatformError("Only an unmarked attempt can be closed locally")
        return self._store.unsent(grant, attempt, None)

    def collect(self, grant, attempt, response):
        """Attach a late acknowledgement to its original attempt without granting a POST."""
        self._check_account()
        return self._collect(grant, attempt, response, from_transport=False)

    def _collect(self, grant, attempt, response, *, from_transport):
        # The live response belongs to the session verified before delivery.
        # A subsequent logout must not discard the already received Location.
        try:
            location = simulation_path(response.headers.get("Location"))
        except (AttributeError, ValueError, PlatformError):
            location = None
        if not location or getattr(response, "status_code", None) not in (200, 201, 202):
            return self._store.receipt(attempt, unknown=True)
        if self._acknowledgements is None:
            raise TaskStorageError("SUBMISSION_NOT_AUTHORIZED")
        self._acknowledgements.retain(self._store, grant, attempt, location, response.status_code,
                                      from_transport=from_transport)
        return self._store.receipt(attempt)

    def read(self, research_id, group_key):
        packet = self._store.read(research_id, group_key)
        if packet["research_id"] != research_id or packet["group_key"] != group_key:
            raise TaskStorageError("GROUP_SCOPE_MISMATCH")
        return associate_results(packet)

    def observe_task(self, snapshot):
        """Observe only original, authorized targets, with no new generation or reservation."""
        original = self._store.targets(snapshot)
        progress = []
        for target in original["targets"]:
            if "reconcile" not in target["allowed_actions"]:
                continue
            entry = {"unit_id": target["unit_id"], "attempt_id": target["attempt_id"]}
            try:
                packet = self.reconcile(target["research_id"], target["group_key"],
                                        scope=current_revision(snapshot), expected=target)
                entry.update(status=packet["status"], attempt_status=packet["attempt_status"])
                if failure := simulation_failure_code(packet):
                    entry["reason"] = failure
            except PlatformError:
                entry["reason"] = "LOGIN_OR_READBACK_REQUIRED"
            except TaskStorageError as error:
                entry["reason"] = error.code
                if error.conflict_id:
                    entry["conflict_id"] = error.conflict_id
            progress.append(entry)
        return dict(self._store.targets(snapshot), progress=progress)

    def reconcile(self, research_id, group_key, *, scope=None, expected=None):
        """Only poll the sealed original location. Never synthesize a send permission."""
        # verified(login=False) checks the subject against the binding. A cold
        # observer must not call account_namespace(), which may POST to log in.
        packet = self.read(research_id, group_key)
        if expected and any(packet[k] != expected[k] for k in ("unit_id", "attempt_id", "group_sha", "intent_id")):
            raise TaskStorageError("ORIGINAL_ATTEMPT_CHANGED")
        if scope:
            packet["observation_scope"] = scope
        if packet["marker_id"] and packet["attempt_status"] in ("SUBMITTING", "UNKNOWN") and not packet["location"]:
            attached = self._store.receipt(packet)
            if attached["location"]:
                packet = self.read(research_id, group_key)
        if packet["attempt_status"] == "SUBMITTED" and packet["location"]:
            original = dict(packet, observation_scope=scope)

            def retain(diagnostic):
                refuse_inline_secrets(diagnostic)
                packet["pending_diagnostic"] = self._store.retain_diagnostic(original, diagnostic)

            with self._transport.verified(self._binding.account_namespace, self._runtime.is_closing, login=False) as channel:
                seen, delay = observation(channel, packet, retain=retain)
            if seen is None:
                return dict(packet, retry_after_seconds=delay)
            self._store.settle(original, seen)
            packet = self.read(research_id, group_key)
        if packet["attempt_status"] == "COMPLETE" and packet["status"] == "RESPONSE_RECEIVED":
            with self._transport.verified(self._binding.account_namespace, self._runtime.is_closing, login=False) as channel:
                details = readback(channel, packet)
            self._store.readback(dict(packet, observation_scope=scope), details)
            packet = self.read(research_id, group_key)
        return packet

    def verify_tags(self, grant, group_key, *, result_id=None):
        packet = self.read(grant.research_id, group_key)
        if packet["status"] != "READ_BACK":
            raise PlatformError("Tags require full readback")
        rows = [row for row in packet["results"] if result_id is None or row["result_id"] == result_id]
        if not rows:
            raise TaskStorageError("GROUP_MEMBER_MISMATCH")
        group = packet["group"]
        for row in rows:
            index = row["member_no"] - 1
            item = group["members"][index]
            if item["payload"]["type"] == "REGULAR" and not row["tag_receipt_id"]:
                if self._tags is None or self._revoked is None:
                    raise TaskStorageError("TAG_AUTHORIZATION_REQUIRED")
                self._check_account()
                def begin(plan):
                    return self._tags.begin_tag(grant, packet, plan)
                with self._transport.verified(self._binding.account_namespace, self._delivery_closed,
                                              login=False, handoff=self._handoff) as channel:
                    receipt = verified_tags(channel, packet, index, begin=begin)
                self._tags.tag(grant, packet, receipt)
        return self.read(grant.research_id, group_key)
