"""Sealed plan, task-local freeze and checkpoint storage. No knowledge pointers."""
from pathlib import Path

from alpha_research.domain.profile_build import (
    ITEM_TRANSITIONS, RECEIPT_STATES, ProfileBuildRequest, ProfilePlanConflict, operation_id, validate_ready_item,
    startable, TERMINAL,
)
from alpha_research.knowledge.intelligence_contracts import digest_value
from alpha_research.state.filesystem import LocalFileSystem as FS
from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.state.sealed import is_sealed_state, write_sealed_json
from alpha_research.state.store import read_json
from alpha_research.state.writer_lock import SingleWriterLock


def _checked(path):
    if not FS.is_symlink_free(path):
        raise ValueError("画像证据路径不可信")
    return path


def _read(path):
    value = read_json(_checked(path))
    if not is_sealed_state(value):
        raise ProfilePlanConflict("画像计划或进度证据缺失或已损坏")
    return value


def check_plan(plan, plan_id, digest):
    if (not is_sealed_state(plan) or type(plan.get("schema_version")) is not int or plan["schema_version"] != 2
            or plan["state_sha256"] != digest_value(digest)
            or plan.get("plan_id") != operation_id(plan_id)):
        raise ProfilePlanConflict("画像计划标识或摘要不一致")
    request = ProfileBuildRequest.parse(plan["request"])
    if request.operation_id != plan_id:
        raise ProfilePlanConflict("画像计划与操作标识不一致")
    if plan["status"] in {"READY", "PARTIAL"}:
        validate_ready_item(plan, request)
    return request


class ProfilePlanStore:
    def __init__(self, root):
        self.directory = Path(root) / "state" / "profile_build_plans"

    def _path(self, plan_id):
        return _checked(self.directory / (operation_id(plan_id) + ".json"))

    def load(self, plan_id, digest):
        plan = _read(self._path(plan_id))
        check_plan(plan, plan_id, digest)
        return plan

    def save_once(self, request, identity, contract, create):
        path = self._path(request.operation_id)
        with SingleWriterLock(path.with_suffix(".lock")):
            if FS.path(path).exists():
                existing = _read(path)
                original = check_plan(existing, request.operation_id, existing["state_sha256"])
                if original != request or existing["identity"] != identity or existing["model"] != contract:
                    raise ProfilePlanConflict("操作标识已绑定其他账号、请求或配置，请重新预览")
                return existing
            plan = {"schema_version": 2, "plan_id": request.operation_id, "identity": identity,
                    "model": contract, "request": request.payload(), **create()}
            if plan["status"] in {"READY", "PARTIAL"}:
                validate_ready_item(plan, request)
            write_sealed_json(_checked(path), plan)
            return plan


class ProfileBuildState:
    """Writes occur under the host freeze lock or the worker's task execution lock."""
    def __init__(self, workspace):
        self.directory = Path(workspace) / "state" / "cognition"
        self.path = _checked(self.directory / "profile_plan.json")

    def frozen(self, row, task):
        record = _read(self.path)
        plan = record["plan"]
        request = check_plan(plan, task.profile_plan, task.plan_sha256)
        if (record.get("schema_version") != 1 or record.get("task_id") != row["task_id"]
                or row["task_id"] != request.operation_id or task.scope != request.scope
                or record.get("command_sha256") != fingerprint_json(row["args"])
                or plan["model"]["selection"] != row["models"] or not startable(plan["status"], task.accept_partial)
                or fingerprint_json(record["rows"]) != plan["rows_sha256"]):
            raise ProfilePlanConflict("任务与封存计划不一致")
        return record

    def freeze(self, row, task, plan, rows):
        if not FS.path(_checked(self.path)).exists():
            write_sealed_json(self.path, {"schema_version": 1, "task_id": row["task_id"],
                              "command_sha256": fingerprint_json(row["args"]), "plan": plan, "rows": rows})
        record = self.frozen(row, task)
        if record["rows"] != rows:
            raise ProfilePlanConflict("任务目录与历史归档不一致")
        return record

    def expansion(self, plan, create=None):
        if not plan["expansions"]:
            return {"items": [], "blocked": []}
        path = _checked(self.directory / "expanded.json")
        if not FS.path(path).exists():
            if create is None:
                return {"items": [], "blocked": []}
            manifest = create()
            write_sealed_json(path, {**manifest, "plan_sha256": plan["state_sha256"]})
        saved = _read(path)
        if saved["plan_sha256"] != plan["state_sha256"]:
            raise ProfilePlanConflict("字段族展开记录不属于当前计划")
        return saved

    def _item_path(self, item):
        return _checked(self.directory / "profile_items" / (digest_value(item["item_id"]) + ".json"))

    @staticmethod
    def _binding(plan, item):
        return {"schema_version": 2, "plan_sha256": plan["state_sha256"],
                "item_id": item["item_id"], "input_sha256": item["input_sha256"],
                "expected": item["expected"], "action": item["action"], "item_sha256": fingerprint_json(item)}

    def progress(self, plan, item):
        path = self._item_path(item)
        if not FS.path(path).exists():
            return {**self._binding(plan, item), "state": "PENDING"}
        record = _read(path)
        if any(k not in record or record[k] != value for k, value in self._binding(plan, item).items()):
            raise ProfilePlanConflict("画像工作项与计划不一致")
        status = record["state"]
        if status in RECEIPT_STATES.values() or status == "UNKNOWN":
            receipt = record["receipt"]
            expected = RECEIPT_STATES[receipt["status"]]
            if (status != expected and not (status == "UNKNOWN" and expected != "CONFLICT")
                    or receipt["sha256"] != record["proposal_sha256"]
                    or record["action"] == "REUSE" and receipt["sha256"] != record["expected"]):
                raise ProfilePlanConflict("画像工作项回执不一致")
        elif status not in TERMINAL | {"INPUT_FROZEN", "DECISION_RECORDED", "PROPOSAL_READY", "BUDGET_PENDING"}:
            raise ProfilePlanConflict("画像工作项状态无效")
        return record

    def checkpoint(self, item, previous, state, **values):
        if (state not in ITEM_TRANSITIONS.get(previous["state"], ())
                and not (previous["state"] not in TERMINAL and state == "FAILED")
                and not (previous["state"] == "INPUT_FROZEN" and state == "UNKNOWN")):
            raise ValueError("invalid profile checkpoint transition")
        record = {**previous, "state": state, **values}
        write_sealed_json(self._item_path(item), record)
        return record

    def summary(self, plan):
        from collections import Counter
        items = [*plan["items"], *self.expansion(plan)["items"]]
        records = [self.progress(plan, item) for item in items]
        counts = Counter(row["state"] for row in records)
        done = sum(counts[k] for k in TERMINAL)
        expanding = bool(plan["expansions"] and not FS.path(_checked(self.directory / "expanded.json")).exists())
        return {"planned": len(items), "processed": done, "states": dict(counts), "awaiting_expansion": expanding,
                "state": "EXPANDING" if expanding and done == len(items) else records[0]["state"]
                if len(items) == 1 else "FINISHED" if done == len(items) else "PARTIAL",
                "receipt": records[0].get("receipt") if len(items) == 1 else None,
                "progress_sha256": fingerprint_json([row.get("state_sha256") for row in records])}
