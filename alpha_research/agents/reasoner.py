"""Enrich an immutable model decision and associate its retained evidence."""
from threading import RLock
from alpha_research.agents.decisions import DecisionRequest
from alpha_research.integrations.model.errors import ModelError


class ResearchReasoner:
    def __init__(self, knowledge, invocations, packs):
        self.knowledge = knowledge
        self.invocations = invocations
        self.packs = packs
        self._pack_lock = RLock()

    def attach_evidence(self, identity, batch_dir):
        bound = self.invocations.attach_batch(identity, batch_dir)
        with self._pack_lock:
            self.packs.attach_batch(bound, self.invocations.calls_for(bound))
        return bound

    def prefers_fixed_field_packets(self, task):
        """Select batching per decision, including when the two tasks use different roles."""
        provider_for = getattr(self.invocations, "provider_for", None)
        return callable(provider_for) and provider_for(task) == "codex_cli"

    def capture_semantic_environment(self, task, context):
        if task not in ("analyze_dataset_semantics", "analyze_field_semantics"):
            raise ModelError("unsupported frozen semantic task")
        return {"route_sha256": self.invocations.route_fingerprint(task),
                "knowledge_pack": self.knowledge.build_pack(task, context)}

    def decide_frozen_semantics(self, task, context, *, identity):
        # Only the semantic workflow freezes a pack before dispatch. Retain
        # it through the same evidence and model journal path as every call.
        if (task not in ("analyze_dataset_semantics", "analyze_field_semantics")
                or not isinstance(context.get("knowledge_pack"), dict)
                or context["knowledge_pack"].get("task") != task
                or context.get("semantic_route_sha256") != self.invocations.route_fingerprint(task)):
            raise ModelError("frozen semantic model route or knowledge changed")
        return self._invoke(task, context, identity, context["knowledge_pack"])

    def decide(self, task, context, *, identity):
        pack = self.knowledge.build_pack(task, context)
        return self._invoke(task, context, identity, pack)

    def _invoke(self, task, context, identity, pack):
        with self._pack_lock:
            ref = self.packs.retain(pack, identity=identity)
        request = DecisionRequest.create(
            task,
            {**context, "knowledge_pack": pack},
            identity=identity,
            knowledge_pack_ref=ref["source_ref"],
        )
        try:
            return self.invocations.invoke(request)
        finally:
            # Intent and knowledge evidence are retained even if a provider fails.
            with self._pack_lock:
                self.packs.attach_batch(identity, self.invocations.calls_for(identity))
