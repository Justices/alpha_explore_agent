from alpha_research.errors import ResearchControlError

from alpha_research.orchestration.contracts.workflow import validate_workflow_request

_ALLOWED_REQUEST = frozenset(
    {
        "objective",
        "region",
        "dataset_ids",
        "category",
        "delay",
        "universe",
        "max_batches",
        "ppa_profile",
    }
)

def _assert_single_regular(task):
    if task.get("workflow") != "regular":
        raise ResearchControlError("local real pilot supports Regular only")
    if (
        task.get("status") != "CREATED"
        or task.get("steps")
        != {
            "validate": "PENDING",
            "execute": "PENDING",
            "qualify": "PENDING",
            "collect": "PENDING",
        }
        or task.get("budget") != {"limit": 1, "used": 0, "reserved": 0}
        or task.get("recovery_target") is not None
    ):
        raise ResearchControlError("pilot requires a fresh, unexecuted one-batch Task")
    request = task.get("request")
    if not isinstance(request, dict) or set(request) - _ALLOWED_REQUEST:
        raise ResearchControlError("pilot request contains unexpected fields")
    validate_workflow_request("regular", request)
    datasets = request.get("dataset_ids")
    if (
        not isinstance(datasets, list)
        or len(datasets) != 1
        or not isinstance(datasets[0], str)
        or not datasets[0]
        or any(
            ch not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-"
            for ch in datasets[0]
        )
    ):
        raise ResearchControlError("pilot requires exactly one pinned Dataset ID")
    if (
        not isinstance(request.get("region"), str)
        or not request["region"]
        or not isinstance(request.get("universe"), str)
        or not request["universe"]
        or type(request.get("delay")) is not int
        or request["delay"] != 1
    ):
        raise ResearchControlError("pilot requires pinned Region/Universe and Delay 1")
    if (
        type(request.get("max_batches", 1)) is not int
        or request.get("max_batches", 1) != 1
    ):
        raise ResearchControlError("pilot permits one research batch only")
    if type(request.get("ppa_profile", False)) is not bool:
        raise ResearchControlError("pilot PPA selector must be boolean")
    return request
