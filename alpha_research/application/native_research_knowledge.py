"""Optional historical native feedback, with no fabricated Dataset scope."""
from alpha_research.knowledge.native_feedback_hints import NativeFeedbackHints


class NativeResearchKnowledge:
    def __init__(self, reader, gateway, verify):
        self.gateway = gateway
        self.hints = NativeFeedbackHints(reader, verify)

    def capture(self, *, scope, family, source_alpha_id=None):
        try:
            scope = {key: scope[key] for key in ("region", "delay", "universe")}
            if not scope["region"] or type(scope["delay"]) is not int or not scope["universe"]:
                return {"status": "NOT_APPLICABLE", "items": []}
            identity = self.gateway.call("research_knowledge_identity")
            return self.hints.read(scope, identity, family=family, source_alpha_id=source_alpha_id)
        except (OSError, RuntimeError, ValueError, KeyError, TypeError):
            return {"status": "UNAVAILABLE", "items": []}
