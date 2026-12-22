from alpha_research.application.research_requests import scope_constraint

from alpha_research.errors import ResearchControlError

from alpha_research.orchestration.contracts.workflow import validate_workflow_request

def _build_request(args, config):
    scope = config["scope"]
    region = scope_constraint(args.region, scope.get("region"), "Region")
    delay = scope_constraint(args.delay, scope.get("delay"), "Delay")
    universe = scope_constraint(args.universe, scope.get("universe"), "Universe")
    if not isinstance(region, str) or not region.strip():
        raise ResearchControlError("offline E2E requires Region")
    if delay is None:
        delay = 1
    if universe is None:
        universe = "TOP3000"
    if type(delay) is not int or delay != 1 or universe != "TOP3000":
        raise ResearchControlError(
            "scripted offline E2E supports Delay 1 and TOP3000 only"
        )
    request = {
        "objective": args.objective,
        "region": region,
        "delay": delay,
        "universe": universe,
    }
    if args.workflow == "regular":
        if args.alpha_id is not None:
            raise ResearchControlError("source Alpha ID only applies to optimization")
        fixed_dataset = scope.get("dataset_id")
        datasets = args.dataset or ([fixed_dataset] if fixed_dataset else None)
        if fixed_dataset and datasets != [fixed_dataset]:
            raise ResearchControlError(
                "requested Datasets conflict with configured scope"
            )
        if datasets is not None and (
            not isinstance(datasets, list)
            or not datasets
            or any(
                not isinstance(dataset_id, str)
                or not dataset_id.strip()
                or any(
                    ch
                    not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-"
                    for ch in dataset_id
                )
                for dataset_id in datasets
            )
            or len(set(datasets)) != len(datasets)
        ):
            raise ResearchControlError(
                "offline E2E requires a nonempty list of unique valid Dataset IDs"
            )
        request["dataset_ids"] = datasets
        request["category"] = scope_constraint(
            args.category, scope.get("category"), "Category"
        )
        request["ppa_profile"] = bool(args.ppa)
    else:
        if args.dataset or args.category is not None or args.ppa:
            raise ResearchControlError(
                "Dataset, Category and PPA apply only to Regular"
            )
        if args.workflow == "optimization":
            if not isinstance(args.alpha_id, str) or not args.alpha_id.strip():
                raise ResearchControlError("optimization requires Alpha ID")
            request["alpha_id"] = args.alpha_id
        elif args.alpha_id is not None:
            raise ResearchControlError("source Alpha ID only applies to optimization")
    validate_workflow_request(args.workflow, request)
    return request
