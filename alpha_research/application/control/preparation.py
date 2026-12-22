from alpha_research.errors import ResearchControlError

from alpha_research.orchestration.contracts.task import is_fresh_research_task

def _assert_fresh(task):
    if not is_fresh_research_task(task):
        raise ResearchControlError(
            "research preparation requires a fresh unexecuted Super/Optimization task"
        )
    req = task["request"]
    if (
        not isinstance(req.get("region"), str)
        or not req["region"].strip()
        or req.get("delay") != 1
        or not isinstance(req.get("universe"), str)
        or req["universe"] != "TOP3000"
    ):
        raise ResearchControlError(
            "offline research mock supports explicit Delay 1 / TOP3000 scope only"
        )
    if task["workflow"] == "optimization" and not req.get("alpha_id"):
        raise ResearchControlError("optimization source Alpha ID required")
