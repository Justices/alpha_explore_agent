"""Freeze the admitted cognition task's exact catalog evidence on the host.

This boundary only reads the existing account catalog. A worker cannot select
another target, ask for a refresh, or obtain a mutable platform connection.
"""
from pathlib import Path
from alpha_research.application.profile_build_state import ProfileBuildState, ProfilePlanStore
from alpha_research.application.profile_items import index_rows, partition
from alpha_research.application.profile_proposals import verified_families
from alpha_research.domain.cognition_tasks import CognitionTask, validate_cognition_admission
from alpha_research.domain.profile_build import startable, dataset_targets
from alpha_research.knowledge.profile_semantics import semantic_input, rebind_body
from alpha_research.knowledge.intelligence_contracts import KnowledgeKey
from alpha_research.state.filesystem import LocalFileSystem as FS
from alpha_research.state.sealed import is_sealed_state, write_sealed_json, seal_state
from alpha_research.state.store import read_json
from alpha_research.state.writer_lock import SingleWriterLock
from alpha_research.state.fingerprint import fingerprint_json


def evidence_path(workspace):
    path = Path(workspace) / "state" / "cognition" / "catalog.json"
    if any(item.is_symlink() for item in (path, *path.parents)):
        raise ValueError("cognition evidence path is untrusted")
    return path


def verify_frozen(record, row):
    if (not is_sealed_state(record) or record.get("schema_version") != 1
            or record.get("task_id") != row["task_id"]
            or record.get("command_sha256") != fingerprint_json(row["args"])):
        raise ValueError("frozen cognition evidence is invalid")
    task = CognitionTask.parse(row["args"])
    partition = record["partition"]
    if (task.include_field_semantics or task.include_dataset_semantics or task.include_signal_patterns) and partition.get("cognition_schema_version") != 3:
        raise ValueError("additional cognition assets require frozen v3 evidence")
    evidence = partition["evidence"]
    expected_kind = "field_catalog" if task.dataset_id is not None else "dataset_catalog"
    if (evidence.get("kind") != expected_kind or evidence.get("retained") is not True or evidence.get("scope") != task.scope
            or partition.get("scope") != task.scope
            or evidence.get("sha256") != partition["snapshot_sha256"]
            or any(evidence.get(key) != value for key, value in task.target.items())):
        raise ValueError("frozen cognition scope mismatch")
    return partition


class CognitionEvidence:
    def __init__(self, tasks, catalog, runtime_id, allocator, *, hints=None, knowledge=None):
        self.tasks, self.catalog = tasks, catalog
        self.runtime_id, self.allocator = runtime_id, allocator
        self.hints = hints
        self.knowledge = knowledge

    def _admitted(self, task_id, launch_id):
        row = self.tasks.load(task_id)
        validate_cognition_admission(row["workflow"], row["args"], row["models"], row["slots"])
        if (row["status"] != "running" or row["launch_id"] != launch_id
                or row.get("runtime_id") != self.runtime_id
                or self.allocator.snapshot()["allocations"].get(task_id) != 0
                or row["active_args"] != row["args"]):
            raise ValueError("cognition evidence requires current admission")
        return row

    def freeze(self, *, task_id, launch_id):
        row = self._admitted(task_id, launch_id)
        task = CognitionTask.parse(row["args"])
        path = evidence_path(self.tasks.workspace(task_id))
        with SingleWriterLock(path.with_suffix(".lock")):
            stop = self.tasks.stop_path(task_id)
            global_stop = self.tasks.root / "state" / "stop.flag"
            if any(p.exists() or p.is_symlink() for p in (stop, global_stop)):
                raise ValueError("cognition task stopped")
            if task.profile_plan:
                return self._freeze_profile(row, task, launch_id, (stop, global_stop))
            if path.exists():
                record = read_json(path)
                partition = verify_frozen(record, row)
                self.catalog.verify_catalog_evidence(partition["evidence"])
                if task.include_dataset_semantics:
                    self._verify_dataset_source(partition, task)
            else:
                read = self.catalog.field_partition if task.dataset_id is not None else self.catalog.category_partition
                partition = read(**task.scope, **task.target, retain=True)
                if self.hints is not None or task.include_field_semantics or task.include_dataset_semantics or task.include_signal_patterns:
                    partition = {**partition, "cognition_schema_version": 3 if task.include_field_semantics
                                 or task.include_dataset_semantics
                                 or task.include_signal_patterns else 2,
                                 "knowledge_hints": self.hints.read(partition, task.workflow) if self.hints is not None
                                 else {"status": "NOT_FOUND", "items": []}}
                if task.include_dataset_semantics:
                    self._verify_dataset_source(partition, task)
                record = seal_state({"schema_version": 1, "task_id": task_id,
                    "command_sha256": fingerprint_json(row["args"]), "partition": partition})
                verify_frozen(record, row)
                if any(p.exists() or p.is_symlink() for p in (stop, global_stop)):
                    raise ValueError("cognition task stopped")
                self._admitted(task_id, launch_id)
                write_sealed_json(path, record)
            return {"status": "FROZEN", "catalog_sha256": partition["snapshot_sha256"],
                    "record_sha256": record["state_sha256"]}

    def _freeze_profile(self, row, task, launch_id, stops):
        state = ProfileBuildState(self.tasks.workspace(row["task_id"]))
        plan = (state.frozen(row, task)["plan"] if FS.path(state.path).exists()
                else ProfilePlanStore(self.tasks.root).load(task.profile_plan, task.plan_sha256))
        if (task.profile_plan != row["task_id"] or not startable(plan["status"], task.accept_partial)
                or plan["sources"]["scope"]["scope"] != task.scope or plan["model"]["selection"] != row["models"]):
            raise ValueError("画像任务与原计划不一致")
        rows = {ref: self.catalog.read_verified_catalog(source) for ref, source in plan["sources"].items()}
        if (fingerprint_json(rows) != plan["rows_sha256"] or
                dataset_targets(plan["request"]["target"], rows["scope"]) != plan["member_ids"]):
            raise ValueError("画像任务目录与原计划不一致")
        archives = {fingerprint_json(plan["sources"][ref]): index_rows(values) for ref, values in rows.items()}
        target = plan["request"]["target"]
        if target["kind"] == "family":
            ref = "fields/" + target["dataset_id"]
            families = verified_families(self.knowledge, partition(plan["sources"][ref], rows[ref]),
                                         target["taxonomy_sha256"])
            members = set(families[target["family_id"]]["member_ids"])
            if "field_semantics" in plan["request"]["stages"] and members != {
                    item["key"]["entity_id"] for item in plan["items"] if item["stage"] == "field_semantics"}:
                raise ValueError("字段族实际成员与计划不一致")
        for item in plan["items"]:
            if any(p.exists() or p.is_symlink() for p in stops):
                raise ValueError("cognition task stopped")
            prior = item["expected"]
            if prior is None:
                continue
            key = KnowledgeKey(**item["key"])
            if self.knowledge is None:
                raise ValueError("画像历史版本读取不可用")
            saved = self.knowledge.version(key, prior)
            if saved["status"] != "AVAILABLE":
                raise ValueError("画像历史版本缺失")
            evidence = saved["record"]["evidence"]
            digest = fingerprint_json(evidence)
            if digest not in archives:
                archives[digest] = index_rows(self.catalog.read_verified_catalog(evidence))
            if item["action"] == "REBIND":
                source = plan["sources"][item["source"]]
                body = rebind_body(key, saved, semantic_input(key, archives[digest]),
                                   semantic_input(key, archives[fingerprint_json(source)]),
                                   source, plan["model"]["sha256"])
                if body["rebind"] != item["proof"]:
                    raise ValueError("旧归档与画像等价证明不一致")
        if any(p.exists() or p.is_symlink() for p in stops):
            raise ValueError("cognition task stopped")
        self._admitted(row["task_id"], launch_id)
        record = state.freeze(row, task, plan, rows)
        return {"status": "FROZEN", "catalog_sha256": plan["sources"]["scope"]["sha256"],
                "record_sha256": record["state_sha256"]}

    def _verify_dataset_source(self, partition, task):
        evidence = partition.get("dataset_evidence")
        if (not isinstance(evidence, dict) or evidence.get("kind") != "dataset_scope_catalog"
                or evidence.get("scope") != task.scope or evidence.get("retained") is not True
                or evidence.get("account_namespace") != partition["evidence"]["account_namespace"]
                or evidence.get("origin") != partition["evidence"]["origin"]):
            raise ValueError("independent Dataset definition requires exact scope archive")
        rows = self.catalog.read_verified_catalog(evidence)
        native = [row for row in rows if row["id"] == task.dataset_id]
        if len(native) != 1 or native[0] != partition.get("dataset"):
            raise ValueError("frozen Dataset definition differs from archived scope catalog")
