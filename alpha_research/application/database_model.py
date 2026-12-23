"""Freeze an exact routed decision and settle the original reservation, without provider I/O."""

from contextlib import contextmanager
from threading import RLock
from typing import Protocol

from alpha_research.agents.configuration import RoleRoutingConfig
from alpha_research.agents.decisions import DecisionRequest
from alpha_research.agents.invocation import model_route_digest, provider_usage
from alpha_research.agents.model_contracts import ProviderReceipt, ProviderResponse
from alpha_research.agents.parallel_calls import CampaignCalls, decision_lane
from alpha_research.domain.task_execution import required_id
from alpha_research.domain.inline_secrets import refuse_inline_secrets
from alpha_research.state.fingerprint import fingerprint_json


class ModelJournal(Protocol):
    def reserve(self, grant, identity, context, dispatch_id, live_ids) -> dict: ...
    def settle(self, ticket, payload, audit) -> dict: ...
    def adopt(self, ticket) -> dict: ...
    def correct(self, usage) -> dict: ...
    def read(self, ticket) -> dict: ...
    def lookup(self, research_id, position) -> dict: ...


class RecordedDecisions:
    def __init__(self, journal: ModelJournal, configuration: dict):
        refuse_inline_secrets(configuration)
        self._route = RoleRoutingConfig.parse(configuration.get("model"))
        self._config_sha = fingerprint_json(configuration)
        self._journal = journal
        self._parallel = CampaignCalls()
        self._lock = RLock()

    @contextmanager
    def provider_turn(self, grant, batch, request, *, position):
        """Hold a process lane during a new provider wait. Never hold a database transaction."""
        key = (grant.research_id, grant.launch_id, required_id(batch.get("batch_id") or position))
        lane = decision_lane(request, batch_key=key)
        with self._parallel.admit(grant.research_id, lane), self._lock:
            live = self._parallel.live_fields(request, batch_key=key)
            ticket = self._reserve(grant, batch, request, position, sorted(live))
            if ticket["new_reservation"]:
                with self._parallel.provider_wait(self._lock, request, ticket["call_id"], batch_key=key):
                    yield ticket
            else:
                yield ticket

    def reserve(self, grant, batch, request: DecisionRequest, *, position):
        """Serial reservation. No exemption from any unresolved field call."""
        return self._reserve(grant, batch, request, position, [])

    def _reserve(self, grant, batch, request, position, live_ids):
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
        if not batch.get("batch_id") or batch.get("item_id"):
            return self._journal.reserve(grant, spec, context, None, live_ids)
        return self._journal.reserve(grant, spec, context, required_id(batch["dispatch_id"]), live_ids)

    def adopt_attribution(self, ticket):
        return self._journal.adopt(ticket)

    def correct_usage(self, usage):
        refuse_inline_secrets(usage)
        return self._journal.correct(usage)

    def settle(self, ticket, *, response=None, error_code=None, error_receipt=None, duration_ms=None):
        if duration_ms is not None and (type(duration_ms) is not int or duration_ms < 0):
            raise ValueError("Invalid duration")
        if response is not None:
            if not isinstance(response, ProviderResponse) or error_code is not None or error_receipt is not None:
                raise ValueError("Conflicting model outcomes")
            receipt = response.receipt
            payload = {"status": "ok", "result": response.decision}
        else:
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
        return self._journal.settle(ticket, payload, {
            "call_id": ticket.get("call_id"), "invocation_sha": ticket.get("invocation_sha"),
            "response_sha": fingerprint_json(payload), "status": payload["status"].upper(),
            "duration_ms": duration_ms,
        })

    def confirm_unknown(self, ticket, *, reason):
        if len(required_id(reason).strip()) < 8:
            raise ValueError("An explicit reason for the unknown model outcome is required")
        return self._journal.settle(ticket, None, {
            "call_id": ticket.get("call_id"), "invocation_sha": ticket.get("invocation_sha"),
            "status": "UNKNOWN", "unknown_reason": reason,
        })

    def read(self, ticket):
        return self._journal.read(ticket)

    def lookup(self, research_id, position):
        """Recover the original call after a lost commit acknowledgement. No send permission."""
        return self._journal.lookup(required_id(research_id), required_id(position))
