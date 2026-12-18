"""Read each published group once for both task totals and Dataset rows."""
from alpha_research.application.queries.dataset_progress import DatasetProgress, READ_ERRORS
from alpha_research.application.queries.prestudy_results import count_prestudy_groups
from alpha_research.domain.simulation_limits import GROUP_SIZE
from alpha_research.state.filesystem import LocalFileSystem as FS
from alpha_research.workflows.regular.field_pipeline.groups import group_child_path


def _empty():
    return dict(published_groups=0, published_expressions=0, waiting=0,
                waiting_expressions=0, submitted=0, read_back=0,
                qualification_pending=0, unresolved=0, budget_skipped=0)


def _group_status(batch, entry, read):
    child = group_child_path(batch, entry["group"])
    intent = child / "simulation_intent.json"
    failure = child / "execution_failure.json"
    if any(FS.path(p).is_symlink() for p in (child.parent, child, failure, intent)):
        raise ValueError("unsafe group evidence")
    if FS.path(failure).is_file():
        reason = read(failure, label="field execution failure")
        if (isinstance(reason, dict) and not FS.path(intent).exists()
                and reason.get("status") == "UNSUBMITTED"
                and reason.get("reason") == "simulation_budget_insufficient_family"
                and reason.get("group_sha256") == entry.get("sha256")):
            return "budget_skipped", False
        return "unresolved", False
    if not FS.path(intent).exists():
        return "waiting", False
    status = read(intent, label="field simulation intent")["status"]
    if status == "READ_BACK":
        result = FS.path(child / "results.json")
        return "read_back", result.is_symlink() or not result.is_file()
    return {"PREPARED": "waiting", "POSTING": "submitted",
            "RESPONSE_RECEIVED": "submitted"}.get(status, "unresolved"), False


def _batch_counts(batch, plan, read):
    groups = plan.get("groups")
    if (plan.get("schema_version") != 2 or not isinstance(groups, list)
            or any(not isinstance(entry, dict)
                   or type(entry.get("size")) is not int or not 1 <= entry["size"] <= GROUP_SIZE
                   or type(entry.get("group")) not in (int, str)
                   for entry in groups)
            or len({str(entry["group"]) for entry in groups}) != len(groups)):
        raise ValueError("unreadable field plan groups")
    counts = _empty()
    for entry in groups:
        counts["published_groups"] += 1
        counts["published_expressions"] += entry["size"]
        try:
            bucket, needs_qualification = _group_status(batch, entry, read)
        except READ_ERRORS:
            bucket, needs_qualification = "unresolved", False
        counts[bucket] += 1
        if bucket == "waiting":
            counts["waiting_expressions"] += entry["size"]
        # Qualification pending is a subset of read-back groups.
        counts["qualification_pending"] += int(needs_qualification)
    return counts


def _context(binding, batch, read):
    path = batch / "batch_context.json"
    if binding.layout != "shared" and not FS.path(path).exists() and not FS.path(path).is_symlink():
        return {}
    context = read(path, label="field batch context")
    if not isinstance(context, dict):
        raise ValueError("unreadable field batch context")
    if binding.layout == "shared" and context.get("research_id") != binding.research_id:
        return None
    return context


def _preparing(runs, binding, datasets, read):
    # The field pool is captured before diagnostics. Avoid historical model
    # and child directories when looking for a not-yet-published active batch.
    if not datasets.active:
        return
    for path in FS.glob(runs, "*/*/*/*/*/batch_context.json"):
        batch = path.parent
        if batch.parent.name not in datasets.active or FS.path(batch / "field_research_plan.json").exists():
            continue
        try:
            context = _context(binding, batch, read)
            if (context and context.get("field_research") is True and not context.get("field_prestudy")
                    and not FS.path(batch / "void.json").exists()):
                datasets.observe(batch, context, {}, _empty())
        except READ_ERRORS:
            datasets.incomplete = True


def expression_queue(binding, *, read, detail=None):
    runs = binding.root / "runs"
    counts = _empty()
    if not FS.is_symlink_free(runs):
        counts["unresolved"] += 1
        if detail is not None:
            counts.update(datasets=[], incomplete=True)
        return counts
    datasets = DatasetProgress(binding, detail) if detail is not None else None
    probe_plans = []
    for path in FS.rglob(runs, "*plan.json"):
        if path.name == "probe_plan.json":
            probe_plans.append(path)
            continue
        if path.name != "field_research_plan.json":
            continue
        try:
            batch = path.parent
            context = _context(binding, batch, read) if datasets or binding.layout == "shared" else {}
            if context is None:
                continue
            plan = read(path, label="field research plan")
            if not isinstance(plan, dict):
                raise ValueError("unreadable field plan")
            if (context.get("dataset_id") and plan.get("dataset_id")
                    and context["dataset_id"] != plan["dataset_id"]):
                raise ValueError("field plan belongs to another Dataset")
            summary = _batch_counts(batch, plan, read)
            for key, amount in summary.items():
                counts[key] += amount
            if datasets is not None:
                datasets.observe(batch, context, plan, summary)
        except READ_ERRORS:
            counts["unresolved"] += 1
            if datasets is not None:
                datasets.incomplete = True
    if datasets is not None:
        _preparing(runs, binding, datasets, read)
        counts["datasets"] = datasets.project()
        counts["incomplete"] = datasets.incomplete
    else:
        counts.pop("waiting_expressions")
        if probe_plans and not counts["published_groups"]:
            count_prestudy_groups(binding, counts, probe_plans)
    return counts
