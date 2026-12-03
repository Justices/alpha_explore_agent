"""Enrich an immutable model decision and associate its retained evidence."""
from alpha_research.agents.decisions import DecisionRequest


class ResearchReasoner:
    def __init__(self, knowledge, invocations, packs):
        self.knowledge = knowledge
        self.invocations = invocations
        self.packs = packs

    def attach_evidence(self, identity, batch_dir):
        bound = self.invocations.attach_batch(identity, batch_dir)
        self.packs.attach_batch(bound, self.invocations.journal.calls_for(bound))
        return bound

    def decide(self, task, context, *, identity):
        pack = self.knowledge.build_pack(task, context)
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
            self.packs.attach_batch(identity, self.invocations.journal.calls_for(identity))
