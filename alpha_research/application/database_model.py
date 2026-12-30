"""Coordinate each confirmed reservation with a single provider turn and verified readback."""

from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from threading import RLock
from typing import Callable, Protocol
from uuid import UUID

from alpha_research.agents.configuration import RoleRoutingConfig
from alpha_research.agents.decisions import DecisionIdentity, DecisionRequest, DecisionResult
from alpha_research.agents.invocation import model_route_digest, provider_usage
from alpha_research.agents.model_contracts import ModelError, ProviderReceipt, ProviderRequest, ProviderResponse
from alpha_research.agents.parallel_calls import CampaignCalls
from alpha_research.clock import utc_now_iso
from alpha_research.domain.task_execution import TaskStorageError, required_id
from alpha_research.domain.inline_secrets import refuse_inline_secrets
from alpha_research.state.fingerprint import fingerprint_json


class BatchDecisions:
    def __init__(self, evaluate, grant, batch, business_id, *, position=None):
        self._evaluate, self.grant, self.batch = evaluate, grant, batch
        self.identity = DecisionIdentity.for_research(business_id, dataset_id=batch.get("dataset_id"))
        self._counts = {}
        self.prefix = batch["batch_id"] if position is None else f"{batch['batch_id']}:{position}"
        self.calls = []

    def invoke(self, request):
        task = request.task
        self._counts[task] = self._counts.get(task, 0) + 1
        position = f"{self.prefix}:{task}:{self._counts[task]}"
        decision, call_id = self._evaluate(self.grant, self.batch, request, position=position)
        self.calls.append(call_id)
        return DecisionResult.create(self.identity, call_id, decision)

    def decide(self, task, context, *, identity=None):
        return self.invoke(DecisionRequest.create(task, context, identity=identity or self.identity))


class ModelReader(Protocol):
    def read(self, ticket) -> dict: ...
    def lookup(self, research_id, position) -> dict: ...


class ModelJournal(ModelReader, Protocol):
    def reserve(self, grant, identity, context, dispatch_id) -> dict: ...
    def settle(self, ticket, payload, audit) -> dict: ...
    def adopt(self, ticket) -> dict: ...


@dataclass(frozen=True)
class ModelDelivery:
    """The guard runs before even constructing a possibly networked provider."""

    check_stop: Callable
    invoke: Callable
    prepare: Callable | None = None
    handoff: Callable | None = None


def model_delivery(factory, config, check_stop, handoff):
    """Construct the provider only when an authorized call actually needs delivery."""
    model = None

    def complete(prepared, _):
        nonlocal model
        if model is None:
            model = factory(config["model"])
            check_stop()
        return model.complete(prepared)

    def prepare(request, call_id):
        return ProviderRequest.create(request.task, request.context, call_id=call_id)

    return ModelDelivery(check_stop, complete, prepare=prepare, handoff=handoff)


def _same_ticket(current, ticket):
    return all(current.get(field) == value for field, value in ticket.items()
               if field not in {"status", "new_reservation"})


def _verified_result(saved, ticket, expected):
    if ticket.get("invocation_sha") != expected:
        raise TaskStorageError("MODEL_INVOCATION_CHANGED")
    current, response, audit = saved["ticket"], saved["response"], saved["audit"]
    if (current["status"] != "OK" or current["call_id"] != ticket["call_id"]
            or not _same_ticket(current, ticket)
            or current["invocation_sha"] != expected or not response or not audit
            or response.get("status") != "ok" or not isinstance(response.get("result"), dict)
            or audit.get("status") != "OK" or audit.get("call_id") != current["call_id"]
            or audit.get("invocation_sha") != expected):
        raise TaskStorageError("MODEL_RECONCILIATION_REQUIRED")
    return response["result"], current["call_id"]


class InvocationIdentity:
    def __init__(self, configuration):
        refuse_inline_secrets(configuration)
        self._route = RoleRoutingConfig.parse(configuration.get("model"))
        self._config_sha = fingerprint_json(configuration)

    def __call__(self, grant, batch, request, position):
        if (not isinstance(request, DecisionRequest)
                or batch.get("research_id") != grant.research_id or batch.get("execution_id") != grant.execution_id
                or batch.get("launch_id") != grant.launch_id):
            raise ValueError("A current database dispatch and decision identity are required")
        context = request.context
        refuse_inline_secrets(context)
        pack = context.get("knowledge_pack")
        digest = fingerprint_json(pack) if pack is not None else None
        if request.knowledge_pack_ref is not None and request.knowledge_pack_ref != digest:
            raise ValueError("Knowledge pack digest changed")
        binding = self._route.resolve(request.task)
        identity = request.identity
        route = model_route_digest(request.task, context, binding.role, binding.backend_name, binding.backend)
        spec = {
            "research_id": grant.research_id, "business_research_id": identity.research_id,
            "batch_id": batch.get("batch_id"), "session_id": identity.session_id,
            "item_id": batch.get("item_id"), "provider": binding.backend.get("provider"),
            "position_key": required_id(position), "call_task": request.task,
            "role": binding.role, "backend": binding.backend_name, "configuration_sha": self._config_sha,
            "route_sha": route, "backend_sha": fingerprint_json(binding.backend),
            "context_sha": fingerprint_json(context), "knowledge_pack_ref": digest,
            "campaign_dataset_id": identity.campaign_dataset_id,
        }
        return spec


class ProfileResultReader(Protocol):
    def decision(self, task_id, position, invocation_sha) -> dict: ...


class ProfileReplay:
    """Only a project-scoped read of the original item. No provider or reservation role."""

    def __init__(self, reader: ProfileResultReader, configuration):
        self._reader = reader
        self._identity = InvocationIdentity(configuration)

    def __call__(self, grant, item, request, *, position):
        expected = fingerprint_json(self._identity(grant, item, request, position))
        saved = self._reader.decision(grant.task_id, position, expected)
        return _verified_result(saved, saved["ticket"], expected)


class RecordedDecisions:
    def __init__(self, journal: ModelJournal, configuration: dict):
        self._identity = InvocationIdentity(configuration)
        self._journal = journal
        self._parallel = CampaignCalls()
        self._lock = RLock()

    @contextmanager
    def _turn(self, grant, batch, request, position):
        dataset = request.identity.campaign_dataset_id
        with self._parallel.admit(grant.research_id, dataset):
            with self._lock:
                ticket, permit = self._reserve(grant, batch, request, position)
                if not dataset or not ticket["new_reservation"]:
                    yield ticket, permit
                    return
            # Other Datasets can use the journal while the provider is busy.
            yield ticket, permit

    def reserve(self, grant, batch, request: DecisionRequest, *, position):
        """Reserve a position without returning the single-use delivery permit."""
        return self._reserve(grant, batch, request, position)[0]

    def _reserve(self, grant, batch, request, position):
        spec = self._identity(grant, batch, request, position)
        dispatch = required_id(batch["dispatch_id"]) if batch.get("batch_id") and not batch.get("item_id") else None
        ticket = self._journal.reserve(grant, spec, request.context, dispatch)
        if (ticket.get("invocation_sha") != fingerprint_json(spec)
                or type(ticket.get("new_reservation")) is not bool
                or ticket.get("research_id") != grant.research_id or ticket.get("position_key") != position
                or ticket.get("batch_id") != spec["batch_id"] or ticket.get("call_task") != request.task
                or ticket.get("session_id") != spec["session_id"]):
            raise TaskStorageError("MODEL_INVOCATION_CHANGED")
        permit = ticket.pop("delivery_permit", None)
        if ticket["new_reservation"]:
            if (ticket.get("launch_id") != grant.launch_id or ticket.get("status") != "IN_FLIGHT"
                    or not ticket.get("call_id") or not isinstance(permit, str)):
                raise TaskStorageError("MODEL_DELIVERY_PERMIT_REQUIRED")
            try:
                if str(UUID(permit)) != permit:
                    raise ValueError
            except ValueError:
                raise TaskStorageError("MODEL_DELIVERY_PERMIT_REQUIRED") from None
        return ticket, permit

    def evaluate(self, grant, item, request, *, position, invoke):
        if not isinstance(invoke, ModelDelivery):
            raise TaskStorageError("MODEL_DELIVERY_GUARD_REQUIRED")
        delivery = invoke
        turn = (nullcontext(self._reserve(grant, item, request, position))
                if item.get("item_id") else self._turn(grant, item, request, position))
        with turn as (ticket, permit):
            if ticket["new_reservation"]:
                self._deliver_once(delivery, request, ticket, permit)
            result = _verified_result(self.read(ticket), ticket, ticket["invocation_sha"])
        if request.task == "attribute_results":
            self.adopt_attribution(ticket)
        return result

    def _deliver_once(self, delivery, request, ticket, permit):
        # Only this frame receives the first reservation's single-use permit. No
        # read or replay returns it. A failed guard permanently consumes the turn.
        try:
            if delivery.check_stop():
                raise TaskStorageError("TASK_STOPPED")
        except Exception:
            self._undelivered(ticket, permit)
            raise
        turn = delivery.handoff("model", ticket["call_id"]) if delivery.handoff else nullcontext(True)
        with turn as allowed:
            if not allowed:
                self._undelivered(ticket, permit)
                raise TaskStorageError("TASK_STOPPED")
            # A preparer may already have contacted the provider. Only an
            # explicit provider receipt can distinguish rejection from ambiguity.
            invoking = False
            try:
                if delivery.prepare:
                    request = delivery.prepare(request, ticket["call_id"])
                    if delivery.check_stop():
                        raise TaskStorageError("TASK_STOPPED")
                invoking = True
                response = delivery.invoke(request, ticket["call_id"])
            except Exception as exc:
                if (invoking and isinstance(exc, ModelError) and isinstance(exc.receipt, ProviderReceipt)
                        and exc.call_id in (None, ticket["call_id"])):
                    self.settle(ticket, error_code="INVALID_DECISION", error_receipt=exc.receipt)
                else:
                    self.confirm_unknown(ticket, reason="provider response unavailable")
                raise
        self.settle(ticket, response=response)

    def _undelivered(self, ticket, permit):
        payload = {"status": "error", "error_code": "NOT_DISPATCHED"}
        proof = {name: ticket[name] for name in ("call_id", "invocation_sha", "launch_id", "position_key")}
        proof.update(status="ERROR", contract="local_delivery_v1", closed_at=utc_now_iso(),
                     reason="delivery_guard_closed", response_sha=fingerprint_json(payload))
        self._journal.settle({**ticket, "delivery_permit": permit}, payload, proof)

    def adopt_attribution(self, ticket):
        return self._journal.adopt(ticket)

    def settle(self, ticket, *, response=None, error_code=None, error_receipt=None, duration_ms=None):
        payload, audit = self._outcome(ticket, response=response, error_code=error_code,
                                       error_receipt=error_receipt, duration_ms=duration_ms)
        try:
            return self._journal.settle(ticket, payload, audit)
        except TaskStorageError as exc:
            if exc.code not in {"DATABASE_UNAVAILABLE", "COMMIT_UNKNOWN", "DATABASE_COMMIT_UNKNOWN"}:
                raise
            # A lost acknowledgement can only be recovered by reading the exact
            # response and audit of this invocation. Never issue a second write.
            saved = self.read(ticket)
            current = saved["ticket"]
            if (not _same_ticket(current, ticket) or current.get("status") != audit["status"]
                    or saved.get("response_sha") != audit["response_sha"]
                    or saved.get("audit_sha") != fingerprint_json(audit)
                    or fingerprint_json(saved["response"]) != saved["response_sha"]
                    or fingerprint_json(saved["audit"]) != saved["audit_sha"]):
                raise TaskStorageError("MODEL_RECONCILIATION_REQUIRED") from exc
            return current

    @staticmethod
    def _outcome(ticket, *, response=None, error_code=None, error_receipt=None, duration_ms=None):
        if duration_ms is not None and (type(duration_ms) is not int or duration_ms < 0):
            raise ValueError("Invalid duration")
        if response is not None:
            if not isinstance(response, ProviderResponse) or error_code is not None or error_receipt is not None:
                raise ValueError("Conflicting model outcomes")
            receipt = response.receipt
            payload = {"status": "ok", "result": response.decision}
        else:
            if error_code == "NOT_DISPATCHED":
                raise ValueError("A local delivery proof is required")
            if error_receipt is not None and not isinstance(error_receipt, ProviderReceipt):
                raise ValueError("Invalid error receipt")
            receipt = error_receipt if error_receipt is not None else ProviderReceipt()
            payload = {"status": "error", "error_code": required_id(error_code)}
        token_in, token_out = provider_usage(receipt)
        if any(n is not None and n < 0 for n in (token_in, token_out)):
            raise ValueError("Negative reported usage")
        payload.update(token_in=token_in, token_out=token_out, thread_id=receipt.thread_id,
                       reported_model=receipt.model, receipt={"usage": receipt.usage,
                                                             "request_metadata": receipt.request_metadata})
        refuse_inline_secrets(payload)
        return payload, {
            "call_id": ticket.get("call_id"), "invocation_sha": ticket.get("invocation_sha"),
            "response_sha": fingerprint_json(payload), "status": payload["status"].upper(),
            "duration_ms": duration_ms,
        }

    def confirm_unknown(self, ticket, *, reason):
        if len(required_id(reason).strip()) < 8:
            raise ValueError("An explicit reason for the unknown model outcome is required")
        return self._journal.settle(ticket, None, {
            "call_id": ticket.get("call_id"), "invocation_sha": ticket.get("invocation_sha"),
            "status": "UNKNOWN", "unknown_reason": reason,
        })

    def read(self, ticket):
        return self._journal.read(ticket)

    def recorded(self, grant, batch, request, *, position):
        """Optional historical advice. Never reserve a turn, dispatch or adopt on a read."""
        expected = fingerprint_json(self._identity(grant, batch, request, position))
        try:
            ticket = self.lookup(grant.research_id, position)
        except TaskStorageError as error:
            if error.code == "EVIDENCE_UNAVAILABLE":
                return None
            raise
        if ticket["status"] != "OK" or ticket["invocation_sha"] != expected:
            return None
        if (ticket["research_id"] != grant.research_id or ticket["batch_id"] != batch["batch_id"]
                or ticket["call_task"] != request.task or ticket["position_key"] != position):
            raise TaskStorageError("MODEL_INVOCATION_CHANGED")
        return _verified_result(self.read(ticket), ticket, expected)

    def lookup(self, research_id, position):
        """Recover the original call after a lost commit acknowledgement. No send permission."""
        return self._journal.lookup(required_id(research_id), required_id(position))
