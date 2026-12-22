"""SimulationHistory owns its injected platform capabilities."""

from alpha_research.integrations.brain.runtime.settings import SimulationSettings


class SimulationHistory:
    @staticmethod
    def payloads(request):
        settings = SimulationSettings.to_platform(request["settings"])
        if request.get("type") == "SUPER":
            return [
                {
                    "type": "SUPER",
                    "settings": settings,
                    "selection": row["selection"],
                    "combo": row["combo"],
                }
                for row in request["variants"]
            ]
        return [
            {"type": "REGULAR", "settings": settings, "regular": row["expression"]}
            for row in request["variants"]
        ]
