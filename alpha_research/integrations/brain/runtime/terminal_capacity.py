from alpha_research.integrations.brain.common import SIMULATION_TERMINAL_FAILURES

def _terminal(response, location):
    return (isinstance(response, dict)
            and str(response.get("status") or "").upper() in SIMULATION_TERMINAL_FAILURES | {"COMPLETE"}
            and response.get("id", location.rsplit("/", 1)[-1]) == location.rsplit("/", 1)[-1]
            and not response.get("children"))
