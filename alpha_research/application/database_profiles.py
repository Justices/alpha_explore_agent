"""Feed database inputs and checkpoints into the existing profile planner and builder."""

from collections import Counter
import json

from alpha_research.domain.prestudy import prestudy_manifest
from alpha_research.domain.task_execution import TaskStorageError

from alpha_research.application.database_discovery import admit_discovery, run_discovery
from alpha_research.application.database_profile_steps import ProfileDecision, profile_configuration, profile_position
from alpha_research.application.profile_build import ProfileBuilder
from alpha_research.application.profile_planning import ProfilePlanner, model_contract
from alpha_research.domain.profile_build import (
    TERMINAL, ProfileBuildRequest, ProfilePlanConflict, validate_plan_start, validate_ready_item,
)
from alpha_research.domain.inline_secrets import refuse_inline_secrets
from alpha_research.state.fingerprint import fingerprint_json


class _Preview:
    def __init__(self, source, config):
        self._source = source
        self._config = config

    def save_once(self, request, identity, contract, create):
        saved = self._source.load()
        if saved:
            if (ProfileBuildRequest.parse(saved["request"]) != request or saved["identity"] != identity
                    or saved["model"] != contract or saved["configuration_sha"] != fingerprint_json(self._config)):
                raise ProfilePlanConflict("预览请求与原计划不一致")
            return saved
        plan = {"schema_version": 2, "kind": "profile", "plan_id": request.operation_id, "identity": identity,
                "model": contract, "configuration_sha": fingerprint_json(self._config),
                "request": request.payload(), **create()}
        if plan["status"] != "UNRESOLVED":
            validate_ready_item(plan, request)
        targets = {}
        items = []
        for item in plan.get("items", []):
            ref = "scope" if item["source"] == "category" else item["source"]
            dataset = item["key"]["dataset_id"]
            target_id = fingerprint_json([ref, dataset])
            target = targets.setdefault(target_id, {"source": ref, "dataset_id": dataset, "target_id": target_id,
                                                    "input_id": self._source.refs[ref]})
            items.append(profile_position(item, target, contract))
        plan.update(items=items, targets=list(targets.values()))
        for step in plan.get("expansions", []):
            step["target_id"] = next(i["target_id"] for i in items if i["position_key"] == step["depends_on"])
        return self._source.save(plan)


class DatabaseProfiles:
    def __init__(self, store, calls):
        self._store = store
        self._calls = calls

    def prestudy(self, payload, configuration, workspace_id, *, prepare_fields=None):
        refuse_inline_secrets(configuration)
        manifest = prestudy_manifest(payload)
        op = manifest["operation_id"]
        if prepare_fields:
            with self._store.planning(op) as source:
                saved = source.load()
            if not saved:
                for group in manifest["groups"]:
                    prepare_fields(dict(manifest["scope"], dataset_id=group["dataset_id"]))
        with self._store.planning(op) as source:
            plan = source.load()
            if plan and plan["request"] != manifest:
                raise ProfilePlanConflict("操作标识已绑定其他字段预研计划")
            if not plan:
                targets = []
                for group in manifest["groups"]:
                    dataset = group["dataset_id"]
                    ref = "selection/" + dataset
                    frozen = source.selection(manifest["scope"], dataset, ref,
                                              [name for name, digest in group["field_refs"]])
                    if [[row["id"], fingerprint_json(row)] for row in json.loads(frozen.raw)] != group["field_refs"]:
                        raise ProfilePlanConflict("字段定义与预研请求不一致")
                    targets.append({"target_id": dataset, "dataset_id": dataset, "operation_id": group["task_id"],
                                    "input_id": str(frozen.evidence_id), "source": ref,
                                    "simulation_limit": group["max_simulations"]})
                plan = source.save({"kind": "prestudy", "plan_id": op, "targets": targets, "request": manifest,
                                    "total_limit": manifest["max_simulations_total"], "slots": manifest.get("simulation_slots", 1)})
        tasks = []
        for target in plan["targets"]:
            command = {"plan_id": op, "target_id": target["target_id"], "plan_sha256": plan["state_sha256"]}
            try:
                with self._store.planning(op) as source:
                    row = source.accept(command, configuration, workspace_id)
            except TaskStorageError as error:
                row = {"status": "ADMISSION_PENDING", "reason": error.code}
            tasks.append({**row, "dataset_id": target["dataset_id"], "operation_id": target["operation_id"],
                          "max_simulations": target["simulation_limit"]})
        return {"plan_id": op, "group_id": op, "tasks": tasks, "plan_sha256": plan["state_sha256"],
                "simulation_slots": plan["slots"], "max_simulations_total": plan["total_limit"],
                "field_count": sum(len(group["field_refs"]) for group in manifest["groups"]),
                "status": "PARTIAL" if any(t.get("status") == "ADMISSION_PENDING" for t in tasks) else "ADMITTED"}

    def discover(self, payload, snapshot, workspace_id):
        return admit_discovery(self._store, payload, snapshot, workspace_id)

    def preview(self, payload, snapshot):
        request = ProfileBuildRequest.parse(payload)
        with self._store.planning(request.operation_id) as source:
            store = _Preview(source, profile_configuration(request, snapshot))
            return ProfilePlanner(store, source, source).preview(request, snapshot)

    def accept(self, authorization, snapshot, workspace_id):
        validate_plan_start(authorization)
        with self._store.planning(authorization["profile_plan_id"]) as source:
            plan = source.load()
            request = ProfileBuildRequest.parse(plan["request"])
            if (authorization["plan_sha256"] != plan["state_sha256"]
                    or any(authorization[k] != v for k, v in request.roles.items())
                    or plan["model"] != model_contract(request, snapshot)):
                raise ProfilePlanConflict("计划或模型授权已变更")
            config = profile_configuration(request, snapshot)
            refuse_inline_secrets(config)
            # The transaction checks all catalog versions only for a first admission.
            # A replay is tied to the accepted plan even after refresh.
            return source.accept({**authorization, "plan_id": plan["plan_id"]}, config, workspace_id)

    def run(self, grant, digest, snapshot, *, invoke, check_stop):
        plan, rows = self._store.frozen(grant.task_id, digest)
        state = _BuildState(self._store, grant)
        if plan.get("workflow") == "research_cognition":
            return run_discovery(plan, rows, snapshot, state, self._calls, invoke, check_stop)
        request = ProfileBuildRequest.parse(plan["request"])
        if plan["model"] != model_contract(request, snapshot):
            raise ProfilePlanConflict("模型契约已变更")
        with self._calls(configuration=profile_configuration(request, snapshot)) as calls:
            def decisions(item, replay):
                progress = state.progress(plan, item)
                return ProfileDecision(calls, grant, progress, replay, invoke)

            return ProfileBuilder(state, self._store, state, decisions=decisions,
                                  usage=state.usage, check_stop=check_stop).run(plan, rows)


class _BuildState:
    def __init__(self, store, grant):
        self.store, self.grant = store, grant
        self.expanded = []

    def usage(self):
        return self.store.usage(self.grant)

    def progress(self, plan, item):
        return self.store.step(self.grant, item["item_id"])

    def checkpoint(self, item, previous, state, **values):
        if "receipt" in values:
            # Publication already committed the matching receipt, version and final state atomically.
            current = self.store.step(self.grant, item["item_id"])
            if current["state"] != state or current["receipt"] != values["receipt"]:
                raise ProfilePlanConflict("发布回执不匹配")
            return current
        return self.store.step(self.grant, item["item_id"], {
            "previous": previous["state"], "revision": previous["revision"], "state": state, "values": values})

    def publish(self, key, record, *, expected):
        return self.store.commit(self.grant, key, record)

    def expansion(self, plan, create):
        entries = plan["expansions"]
        saved = [self.store.expand(self.grant, entry["depends_on"]) for entry in entries]
        generated = create() if any(not part for part in saved) else {"items": [], "blocked": []}
        for entry, part in zip(entries, saved):
            parent = entry["depends_on"]
            if not part:
                source = next(i for i in plan["items"] if i["position_key"] == parent)
                items = [profile_position(i, source, plan["model"]) for i in generated["items"] if parent in i["depends_on"]]
                if not items:
                    continue
                part = self.store.expand(self.grant, parent, {"items": items})
            self.expanded.extend(part["items"])
        return {"items": self.expanded, "blocked": generated["blocked"]}

    def summary(self, plan):
        rows = [self.progress(plan, item) for item in [*plan["items"], *self.expanded]]
        counts = Counter(row["state"] for row in rows)
        done = sum(counts[k] for k in TERMINAL)
        return {"planned": len(rows), "processed": done, "states": dict(counts),
                "state": "FINISHED" if done == len(rows) else "PARTIAL"}
