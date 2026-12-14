"""Durable admission of explicit multi-Dataset diagnostic child tasks.

Every child uses the existing Regular prestudy runner and one Simulation slot.
The group owns only request identity and budget partitioning, not POSTs or
platform occupancy. A retry reuses the original child operation IDs.
"""
from pathlib import Path
import re
from uuid import UUID, uuid5

from alpha_research.domain.field_selection import field_refs
from alpha_research.domain.requests import RegularRequest
from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.state.sealed import is_sealed_state, write_sealed_json
from alpha_research.state.store import read_json
from alpha_research.state.writer_lock import SingleWriterLock
from alpha_research.workflows.regular.field_probe_plan import MAX_PROBES_PER_FIELD


class FieldPrestudyGroup:
    def __init__(self, root, catalog, application):
        self.root = Path(root)
        self.catalog = catalog
        self.application = application

    def start(self, request):
        required = {"region", "delay", "universe", "groups", "allow_brain_simulation", "operation_id"}
        legacy_budget = isinstance(request, dict) and "max_simulations_total" in request
        if legacy_budget:
            required.add("max_simulations_total")
        if not isinstance(request, dict) or set(request) != required or request["allow_brain_simulation"] is not True:
            raise ValueError("跨 Dataset 预研需要明确范围、字段分组和回测授权")
        region, delay, universe, operation = (request[key] for key in
                                              ("region", "delay", "universe", "operation_id"))
        if (type(delay) is not int or delay != 1 or not isinstance(operation, str)
                or re.fullmatch(r"[0-9a-f]{32}", operation) is None
                or any(not isinstance(value, str) or re.fullmatch(r"[A-Za-z0-9_-]{1,120}", value) is None
                       for value in (region, universe))):
            raise ValueError("跨 Dataset 预研范围或操作标识无效")
        groups = request["groups"]
        if not isinstance(groups, list) or not 1 <= len(groups) <= 16:
            raise ValueError("跨 Dataset 预研需要 1–16 个明确分组")
        planned, dataset_ids, field_count = [], set(), 0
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
            limit = group["max_simulations"] if legacy_budget else len(refs) * MAX_PROBES_PER_FIELD
            resolved = RegularRequest("Field diagnostic preparation", region, dataset_ids=(dataset_id,),
                delay=delay, universe=universe, max_batches=1, mode="field_prestudy",
                max_simulations=limit, prestudy_fields=refs)
            command = ["prestudy-fields", "--region", resolved.region, "--delay", "1",
                       "--universe", resolved.universe, "--dataset", dataset_id]
            for field_id, digest in refs:
                command.extend(["--field-ref", field_id + "=" + digest])
            command.extend(["--max-simulations", str(resolved.max_simulations), "--allow-brain-simulation"])
            planned.append({"dataset_id": dataset_id, "task_id": uuid5(UUID(hex=operation), dataset_id).hex,
                            "field_refs": [list(ref) for ref in refs],
                            "max_simulations": resolved.max_simulations, "command": command})
        derived_total = sum(row["max_simulations"] for row in planned)
        if field_count > 100 or derived_total > 1200:
            raise ValueError("最多 100 个字段与 1200 条诊断表达式")
        if legacy_budget and (type(request["max_simulations_total"]) is not int
                or request["max_simulations_total"] != derived_total):
            raise ValueError("总预算必须等于各 Dataset 显式预算之和")
        planned.sort(key=lambda row: row["dataset_id"])
        manifest = {"schema_version": 1 if legacy_budget else 2, "operation_id": operation,
                    "scope": {"region": region, "delay": delay, "universe": universe},
                    "max_simulations_total": derived_total, "groups": planned}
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
                    row = self.application.start("regular", group["command"], None, 1,
                                                 operation_id=group["task_id"])
                except RuntimeError as exc:
                    tasks.append({"dataset_id": group["dataset_id"], "task_id": group["task_id"],
                                  "status": "ADMISSION_PENDING", "reason": type(exc).__name__,
                                  "max_simulations": group["max_simulations"]})
                    continue
                tasks.append({"dataset_id": group["dataset_id"], "task_id": row["task_id"],
                              "status": row["status"], "max_simulations": group["max_simulations"]})
        status = "PARTIAL" if any(row["status"] == "ADMISSION_PENDING" for row in tasks) else "ADMITTED"
        return {"group_id": operation, "status": status, "tasks": tasks,
                "max_simulations_total": derived_total, "field_count": field_count}
