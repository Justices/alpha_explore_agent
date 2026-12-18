"""Durable admission of explicit multi-Dataset diagnostic child tasks.

Each child uses the existing Regular runner and shared account reservation.
The group owns only request identity and budget partitioning, not POSTs or
platform occupancy. A retry reuses the original child operation IDs.
"""
from pathlib import Path
import re
from uuid import UUID, uuid5

from alpha_research.domain.field_selection import field_refs
from alpha_research.domain.simulation_limits import simulation_slots
from alpha_research.domain.requests import RegularRequest
from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.state.sealed import is_sealed_state, write_sealed_json
from alpha_research.state.store import read_json
from alpha_research.state.writer_lock import SingleWriterLock
from alpha_research.domain.field_probe_policy import (
    MAX_FIELDS_PER_PRESTUDY,
    MAX_PRESTUDY_DATASETS,
    MAX_PRESTUDY_SIMULATIONS,
    MAX_PROBES_PER_FIELD,
)


def prestudy_command(request, slots):
    """Preserve legacy command bytes for sealed admissions and retries."""
    command = ["prestudy-fields", "--region", request.region, "--delay", str(request.delay),
               "--universe", request.universe, "--dataset", request.dataset_ids[0]]
    if request.prestudy_fields is None:
        command.extend(["--field-offset", str(request.prestudy_offset), "--field-count", str(request.prestudy_count)])
    else:
        for field_id, digest in request.prestudy_fields:
            command.extend(["--field-ref", field_id + "=" + digest])
    command.extend(["--max-simulations", str(request.max_simulations), "--allow-brain-simulation"])
    if slots != 1:
        command.extend(["--simulation-slots", str(slots)])
    for key in request.missing_probes or ():
        command.extend(["--missing-probe", key])
    return command


def allocate_probe_budget(capacities, cap):
    """Deterministic round-robin, bounded by each Dataset's template capacity."""
    if not capacities or any(type(value) is not int or value < 1 for value in capacities.values()):
        raise ValueError("字段预研预算分组无效")
    if type(cap) is not int or not len(capacities) <= cap <= sum(capacities.values()):
        raise ValueError("总预算必须至少覆盖每个 Dataset 一条且不超过完整模板上限")
    limits = {name: 0 for name in sorted(capacities)}
    remaining = cap
    while remaining:
        for name in limits:
            if remaining and limits[name] < capacities[name]:
                limits[name] += 1
                remaining -= 1
    return limits


class FieldPrestudyGroup:
    def __init__(self, root, catalog, application):
        self.root = Path(root)
        self.catalog = catalog
        self.application = application

    def start(self, request):
        required = {"region", "delay", "universe", "groups", "allow_brain_simulation", "operation_id"}
        legacy_budget = isinstance(request, dict) and "max_simulations_total" in request
        capped = isinstance(request, dict) and "simulation_budget_cap" in request
        if isinstance(request, dict) and "simulation_slots" in request:
            required.add("simulation_slots")
        if legacy_budget and capped:
            raise ValueError("不可混合两种显式预算契约")
        if legacy_budget:
            required.add("max_simulations_total")
        if capped:
            required.add("simulation_budget_cap")
        if not isinstance(request, dict) or set(request) != required or request["allow_brain_simulation"] is not True:
            raise ValueError("跨 Dataset 预研需要明确范围、字段分组和回测授权")
        slots = simulation_slots(request.get("simulation_slots", 1))
        region, delay, universe, operation = (request[key] for key in
                                              ("region", "delay", "universe", "operation_id"))
        if (type(delay) is not int or delay != 1 or not isinstance(operation, str)
                or re.fullmatch(r"[0-9a-f]{32}", operation) is None
                or any(not isinstance(value, str) or re.fullmatch(r"[A-Za-z0-9_-]{1,120}", value) is None
                       for value in (region, universe))):
            raise ValueError("跨 Dataset 预研范围或操作标识无效")
        groups = request["groups"]
        if not isinstance(groups, list) or not 1 <= len(groups) <= MAX_PRESTUDY_DATASETS:
            raise ValueError("跨 Dataset 预研需要 1–16 个明确分组")
        planned, dataset_ids, field_count = [], set(), 0
        # Validate and freeze explicit field identities before deriving any child command.
        validated = []
        for group in groups:
            expected_group = {"dataset_id", "field_refs"}
            if legacy_budget:
                expected_group.add("max_simulations")
            if not isinstance(group, dict) or set(group) != expected_group:
                raise ValueError("字段预研分组参数无效")
            dataset_id = group["dataset_id"]
            if (not isinstance(dataset_id, str) or re.fullmatch(r"[A-Za-z0-9_-]{1,120}", dataset_id) is None
                    or dataset_id in dataset_ids):
                raise ValueError("字段预研 Dataset 必须唯一且有效")
            dataset_ids.add(dataset_id)
            refs = field_refs(group["field_refs"])
            field_count += len(refs)
            validated.append((dataset_id, refs, group))
        if field_count > MAX_FIELDS_PER_PRESTUDY:
            raise ValueError("最多 100 个字段与 1200 条诊断表达式")
        capacities = {dataset_id: len(refs) * MAX_PROBES_PER_FIELD
                      for dataset_id, refs, _ in validated}
        allocated = allocate_probe_budget(capacities, request["simulation_budget_cap"]) if capped else capacities
        for dataset_id, refs, group in validated:
            limit = group["max_simulations"] if legacy_budget else allocated[dataset_id]
            resolved = RegularRequest("Field diagnostic preparation", region, dataset_ids=(dataset_id,),
                delay=delay, universe=universe, max_batches=1, mode="field_prestudy",
                max_simulations=limit, prestudy_fields=refs)
            command = prestudy_command(resolved, slots)
            planned.append({"dataset_id": dataset_id, "task_id": uuid5(UUID(hex=operation), dataset_id).hex,
                            "field_refs": [list(ref) for ref in refs],
                            "max_simulations": resolved.max_simulations, "command": command})
        derived_total = sum(row["max_simulations"] for row in planned)
        if derived_total > MAX_PRESTUDY_SIMULATIONS:
            raise ValueError("最多 100 个字段与 1200 条诊断表达式")
        if legacy_budget and (type(request["max_simulations_total"]) is not int
                or request["max_simulations_total"] != derived_total):
            raise ValueError("总预算必须等于各 Dataset 显式预算之和")
        planned.sort(key=lambda row: row["dataset_id"])
        manifest = {"schema_version": 3 if capped else 1 if legacy_budget else 2, "operation_id": operation,
                    "scope": {"region": region, "delay": delay, "universe": universe},
                    "max_simulations_total": derived_total, "groups": planned}
        if slots != 1:
            manifest["simulation_slots"] = slots
        folder = self.root / "state" / "field_prestudy_groups"
        path = folder / (operation + ".json")
        if any(item.is_symlink() for item in (path, *path.parents)):
            raise ValueError("untrusted field prestudy group path")
        with SingleWriterLock(folder / (operation + ".lock")):
            if path.exists():
                saved = read_json(path)
                if not is_sealed_state(saved) or {k: v for k, v in saved.items() if k != "state_sha256"} != manifest:
                    raise ValueError("operation ID belongs to a different prestudy group")
            else:
                for group in planned:
                    partition = self.catalog.field_partition(region=region, delay=delay, universe=universe,
                                                              dataset_id=group["dataset_id"])
                    if (partition["scope"] != manifest["scope"] or
                            partition["evidence"]["dataset_id"] != group["dataset_id"]):
                        raise ValueError("prestudy group platform scope mismatch")
                    available = {row["id"]: fingerprint_json(row) for row in partition["rows"]}
                    if any(available.get(field_id) != digest for field_id, digest in group["field_refs"]):
                        raise ValueError("prestudy field definition changed or is unavailable")
                write_sealed_json(path, manifest)
            tasks = []
            for group in planned:
                try:
                    row = self.application.start("regular", group["command"], None, slots,
                                                 operation_id=group["task_id"])
                except RuntimeError as exc:
                    tasks.append({"dataset_id": group["dataset_id"], "task_id": group["task_id"],
                                  "status": "ADMISSION_PENDING", "reason": type(exc).__name__,
                                  "max_simulations": group["max_simulations"]})
                    continue
                tasks.append({"dataset_id": group["dataset_id"], "task_id": row["task_id"],
                              "status": row["status"], "max_simulations": group["max_simulations"]})
        status = "PARTIAL" if any(row["status"] == "ADMISSION_PENDING" for row in tasks) else "ADMITTED"
        return {"group_id": operation, "status": status, "tasks": tasks, "simulation_slots": slots,
                "max_simulations_total": derived_total, "field_count": field_count}
