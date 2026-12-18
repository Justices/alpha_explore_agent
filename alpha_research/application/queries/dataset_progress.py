"""Task-local, read-only Dataset production and semantic progress."""
from datetime import datetime

from alpha_research.application.queries.research.progress import ResearchProgressQuery
from alpha_research.domain.simulation_limits import MAX_SLOTS
from alpha_research.state.filesystem import LocalFileSystem as FS
from alpha_research.state.trusted_evidence import read_trusted_json


READ_ERRORS = (OSError, ValueError, TypeError, KeyError, IndexError, RuntimeError, AttributeError)


def task_slots(row, platform):
    """Complete the observed occupancy with the task's actual allocation."""
    requested = row.get("slots")
    requested = requested if type(requested) is int and 0 <= requested <= MAX_SLOTS else 0
    allocated = row.get("reserved_slots")
    pending = row.get("pending_simulations")
    seats = max(requested, allocated or 0, pending or 0)
    observations = platform.get("occupied_slots")
    confirmed = isinstance(observations, list) and len(observations) == pending
    occupied = {slot["number"]: slot for slot in observations} if confirmed else {}
    slots = []
    for number in range(1, max(seats, max(occupied, default=0)) + 1):
        if number in occupied:
            slots.append(occupied[number])
            continue
        if allocated is None or pending is None or (pending and not confirmed):
            state = "unavailable"
        elif number <= allocated:
            state = "idle"
        else:
            state = "unallocated"
        slots.append(dict(number=number, state=state, expressions=0 if state == "idle" else None,
                          dataset_id=None, kind=None))
    return slots


def _time(value):
    if not isinstance(value, str):
        return None
    try:
        stamp = datetime.fromisoformat(value)
        return stamp.timestamp() if stamp.tzinfo is not None else None
    except (OSError, ValueError, OverflowError):
        return None


def _field_progress(batch, targets, plan, dataset):
    """Only committed field rows count, including validated cache hits."""
    if (not isinstance(targets, list) or not targets
            or any(not isinstance(field, str) or not field for field in targets)
            or len(targets) != len(set(targets))):
        raise ValueError("invalid frozen field pool")
    path = batch / "dataset_semantic_profile.json"
    if not FS.path(path).exists() and not FS.path(path).is_symlink():
        if plan.get("groups") or plan.get("generation_complete") or plan.get("structure_plan"):
            return None
        return 0
    saved = read_trusted_json(path, label="field analysis checkpoint")
    if (saved.get("origin_inputs") or {}).get("dataset_id", dataset) != dataset:
        raise ValueError("field analysis Dataset mismatch")
    fields = saved["profile"]["fields"]
    if not isinstance(fields, list):
        raise ValueError("invalid field analysis rows")
    observed = {row["field_id"] for row in fields}
    if (len(observed) != len(fields) or not observed.issubset(targets)
            or saved.get("complete", len(observed) == len(targets)) is not (len(observed) == len(targets))):
        raise ValueError("field analysis differs from its frozen pool")
    return len(observed)


class DatasetProgress:
    """Count expressions across batches, with one current field pool per Dataset."""

    def __init__(self, binding, task):
        self.rows = {}
        self.latest = {}
        self.active = {}
        self.blocked = set()
        self.incomplete = False
        self.live = task.get("status") in ("running", "recovering")
        scope = task.get("task_scope") or {}
        for dataset in scope.get("dataset_ids") or [scope.get("dataset")]:
            if dataset:
                self._row(dataset)
        pinned = (task.get("outcome") or {}).get("campaign_id") or task.get("campaign_id")
        for path in ResearchProgressQuery(binding.root).campaign_paths():
            if pinned and pinned != path.stem:
                continue
            if binding.layout == "shared" and binding.research_id != "regular:campaign:" + path.stem:
                continue
            try:
                campaign = read_trusted_json(path, label="task Campaign schedule")
                if campaign.get("deleted_at") or campaign.get("campaign_id") != path.stem:
                    continue
                self._schedule(campaign)
            except READ_ERRORS:
                self.incomplete = True

    def _row(self, dataset):
        if not isinstance(dataset, str) or not dataset.strip():
            raise ValueError("missing Dataset identity")
        return self.rows.setdefault(dataset, dict(
            dataset_id=dataset, universe=None, analyzed_fields=None, total_fields=None,
            published_expressions=0, waiting_expressions=0, stage="scheduled"))

    def _schedule(self, campaign):
        items = campaign.get("items", [])
        for item in items:
            self._row(item["dataset_id"])
        self.blocked.update(campaign.get("dataset_blocks", {}))
        for pending in campaign.get("pending_batches", []):
            self.blocked.add(items[pending["item_index"]]["dataset_id"])
        running = list(campaign.get("running_batches", []))
        if campaign.get("active_item") is not None:
            running.append(dict(item_index=campaign["active_item"], started_at=campaign.get("active_started_at")))
        for work in running:
            index = work["item_index"]
            if type(index) is not int or not 0 <= index < len(items):
                raise ValueError("invalid active Dataset scope")
            item = items[index]
            self.active[item["dataset_id"]] = (_time(work.get("started_at")), item.get("universe"))

    def observe(self, batch, context, plan, counts):
        dataset = plan.get("dataset_id") or context.get("dataset_id")
        if context.get("dataset_id", dataset) != dataset:
            raise ValueError("mismatched field plan")
        row = self._row(dataset)
        row["published_expressions"] += counts["published_expressions"]
        row["waiting_expressions"] += counts["waiting_expressions"]
        if counts["unresolved"]:
            self.blocked.add(dataset)
        # Order by the original batch start, never by the last group readback.
        started = _time(context.get("started_at"))
        key = (started or 0, batch.name)
        if dataset in self.latest and key <= self.latest[dataset][0]:
            return
        targets = plan.get("target_field_ids")
        if targets is None:
            targets = [f["id"] for f in context.get("fields", [])]
        scope = context.get("scope") or plan.get("simulation_settings") or {}
        universe = scope.get("universe")
        # Retain only the small facts needed for the latest profile per Dataset.
        summary = {k: bool(plan.get(k)) for k in ("groups", "structure_plan", "generation_complete")}
        self.latest[dataset] = (key, batch, targets, universe, summary, counts)

    def project(self):
        for dataset, row in self.rows.items():
            started, universe = self.active.get(dataset, (None, None))
            latest = self.latest.get(dataset)
            if not latest or (started and started > latest[0][0]):
                if dataset in self.active:
                    row.update(universe=universe, stage="preparing" if self.live else "paused")
            else:
                _, batch, targets, universe, plan, counts = latest
                row["universe"] = universe
                try:
                    done = _field_progress(batch, targets, plan, dataset)
                    row.update(analyzed_fields=done, total_fields=len(targets))
                    if done is None:
                        self.incomplete = True
                    row["stage"] = self._stage(done, len(targets), plan, counts)
                except READ_ERRORS:
                    self.incomplete = True
                    row["stage"] = "unknown"
            if dataset in self.blocked:
                row["stage"] = "blocked"
        return list(self.rows.values())

    def _stage(self, done, total, plan, counts):
        if counts["submitted"]:
            return "submitted" if self.live else "blocked"
        if counts["waiting"]:
            return "waiting" if self.live else "paused"
        if plan["generation_complete"]:
            return "read_back" if counts["read_back"] else "finished"
        if not self.live:
            return "paused"
        if done is None:
            return "unknown"
        if done < total:
            return "analyzing"
        return "generating" if plan["structure_plan"] else "planning"
