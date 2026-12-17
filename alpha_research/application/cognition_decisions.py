"""Adapter to the existing governed model journal; not a task scheduler."""
from alpha_research.agents.decisions import DecisionIdentity, DecisionRequest


class RecordedCognitionDecisions:
    TASKS = frozenset({"discover_data_taxonomy", "discover_research_directions",
                       "discover_data_taxonomy_v2", "discover_research_directions_v2",
                       "discover_field_semantics_v1", "discover_dataset_semantics_v1",
                       "discover_research_patterns_v1", "discover_dataset_semantics_v2",
                       "discover_field_semantics_v2", "discover_family_semantics_v1"})

    def __init__(self, invocations, *, research_id, batch_dir=None, allow_model=False, stopped=None,
                 replay_only=False):
        if allow_model is not True:
            raise ValueError("explicit cognition model authorization required")
        if not isinstance(research_id, str) or not research_id.startswith("intelligence:"):
            raise ValueError("independent cognition research identity required")
        if batch_dir is None:
            raise ValueError("independent cognition evidence workspace required")
        self.invocations = invocations
        self.stopped = stopped
        self.replay_only = replay_only
        self.identity = DecisionIdentity.for_research(research_id, batch_dir=batch_dir)

    def decide(self, task, context):
        if task not in self.TASKS:
            raise ValueError("unsupported cognition decision")
        if self.stopped is not None:
            self.stopped()
        request = DecisionRequest.create(task, context, identity=self.identity)
        result = (self.invocations.invoke(request, replay_only=True) if self.replay_only
                  else self.invocations.invoke(request))
        if result.identity.research_id != self.identity.research_id:
            raise ValueError("cognition decision identity mismatch")
        return {"decision": result.decision, "call_id": result.call_id,
                "research_id": self.identity.research_id}
