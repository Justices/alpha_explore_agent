"""Provider-specific request binding and durable usage evidence adapter."""

from alpha_research.agents.backend_validation import uses_codex_research_thread
from alpha_research.agents.model_contracts import ModelError, ProviderRequest
from alpha_research.integrations.model.evidence import read_trusted_json
from alpha_research.integrations.model.providers.codex_usage import CodexUsageJournal, codex_thread_path
from alpha_research.integrations.model.unbound import UnboundCallVerifier
from alpha_research.integrations.model.usage_metrics import receipt_cache_metrics


class ProviderInvocationLifecycle:
    """Adapt provider session/receipt details without owning model execution."""

    def __init__(self, journal):
        self.state_root = journal.logs_root.parent
        self.journal = journal
        self.unbound = UnboundCallVerifier(journal)

    def _thread_path(self, research_id, role, call_id):
        if research_id.startswith("regular:campaign:"):
            record = read_trusted_json(self.journal.call_paths(call_id)[2], label="Campaign call")
            if (record.get("call_id") != call_id or record.get("research_id") != research_id
                    or record.get("agent_role") != role):
                raise ModelError("Campaign provider session identity changed")
            lane = record.get("provider_lane")
            if lane:
                research_id = f"{research_id}:lane:{lane}"
        return codex_thread_path(self.state_root, research_id, role)

    def request(self, config, task, context, *, research_id, role, call_id):
        if uses_codex_research_thread(config, task):
            return ProviderRequest.create(
                task, context,
                thread_path=self._thread_path(research_id, role, call_id),
                call_id=call_id,
            )
        return ProviderRequest.create(task, context)

    @staticmethod
    def usage_evidence(receipt):
        usage = receipt.usage if receipt is not None else None
        evidence = usage.get("codex_usage") if isinstance(usage, dict) else None
        return evidence if isinstance(evidence, dict) else None

    @staticmethod
    def cache_metrics(receipt, *, config):
        return receipt_cache_metrics(
            receipt.usage if receipt is not None else None, provider=config.get("provider")
        )

    def acknowledge(self, research_id, role, call_id, payload):
        evidence = payload.get("usage_evidence")
        if evidence is not None:
            path = self._thread_path(research_id, role, call_id)
            CodexUsageJournal(path).acknowledge(call_id, evidence)

    def unbound_owner(self, research_id, record):
        return self.unbound.batch_owner(research_id, record)

    def verify_unbound(self, research_id, record, *, task, role, backend, route_sha):
        payload = self.unbound.verify(
            research_id, record, task=task, role=role, backend=backend, route_sha=route_sha
        )
        path = self._thread_path(research_id, role, record["call_id"])
        binding = read_trusted_json(path, label="Codex thread binding")
        if binding != {"status": "bound", "thread_id": payload["usage_evidence"]["thread_id"]}:
            raise ModelError("saved unbound response differs from its research thread")
        if CodexUsageJournal(path).evidence(record["call_id"]) != payload["usage_evidence"]:
            raise ModelError("saved unbound response differs from its usage observation")
        return payload
