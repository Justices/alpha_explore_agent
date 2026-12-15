"""One fixed control checkpoint implements the domain's evidence/binding ports."""

from dataclasses import dataclass


@dataclass(frozen=True)
class ControlStepBinding:
    task_id: str
    step: str
    tasks: object
    bindings: object
    events: object

    def bind_research_identity(self, research_id):
        return self.bindings.bind_research_identity(self.task_id, research_id)

    def bind_recovery_target(self, kind, reference):
        return self.bindings.bind_recovery_target(self.task_id, kind, reference)

    def recovery_target(self):
        return self.tasks.load(self.task_id).recovery_target

    def emit(self, event_type, payload):
        return self.events.emit(
            self.tasks.load(self.task_id),
            event_type,
            step=self.step,
            payload=payload,
            research_id=payload.get("research_id"),
        )
