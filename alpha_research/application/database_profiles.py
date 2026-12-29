"""Feed database inputs and checkpoints into the existing profile planner and builder."""

from collections import Counter

from alpha_research.application.prestudy_admission import admit_prestudy, replay_prestudy
from alpha_research.application.database_model import ModelDelivery
from alpha_research.application.database_discovery import admit_discovery, run_discovery
from alpha_research.application.database_profile_steps import ProfileDecisions, profile_configuration, profile_position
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
    def __init__(self, store, calls, reader=None):
        self._reader = reader
        self._store = store
        self._calls = calls

    def prestudy(self, payload, configuration, workspace_id, *, prepare_fields=None, command=None):
        return admit_prestudy(self._store, payload, configuration, workspace_id, prepare_fields, command=command)

    def replay_prestudy(self, payload):
        return replay_prestudy(self._store, payload)

    def prestudy_receipt(self, operation):
        return self._store.prestudy_receipt(operation)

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
        if not isinstance(invoke, ModelDelivery):
            invoke = ModelDelivery(check_stop, invoke)
        plan, rows = self._store.frozen(grant.task_id, digest)
        state = _BuildState(self._store, grant)
        if plan.get("workflow") == "research_cognition":
            return run_discovery(plan, rows, snapshot, state, self._calls, self._reader, invoke, check_stop)
        request = ProfileBuildRequest.parse(plan["request"])
        if plan["model"] != model_contract(request, snapshot):
            raise ProfilePlanConflict("模型契约已变更")
        steps = ProfileDecisions(profile_configuration(request, snapshot), self._calls, self._reader, invoke)

        def decisions(item, replay):
            return steps.bind(grant, state.progress(plan, item), replay)

        return ProfileBuilder(state, self._store, state, decisions=decisions,
                              usage=state.usage, check_stop=check_stop).run(plan, rows)


class _BuildState:
    def __init__(self, store, grant):
        self._store, self.grant = store, grant
        self.expanded = []

    def usage(self):
        return self._store.usage(self.grant)

    def publication_outcome(self):
        return self._store.progress(self.grant.task_id)

    def extend(self, parent, items):
        frozen = self._store.expand(self.grant, parent)
        return frozen or self._store.expand(self.grant, parent, {"items": items})

    def progress(self, plan, item):
        saved = self._store.progress(self.grant.task_id, item["item_id"])
        return saved or self._store.step(self.grant, item["item_id"])

    def checkpoint(self, item, previous, state, **values):
        if "receipt" in values:
            # Publication already committed the matching receipt, version and final state atomically.
            current = self._store.progress(self.grant.task_id, item["item_id"])
            if current["state"] != state or current["receipt"] != values["receipt"]:
                raise ProfilePlanConflict("发布回执不匹配")
            return current
        return self._store.step(self.grant, item["item_id"], {
            "previous": previous["state"], "revision": previous["revision"], "state": state, "values": values})

    def publish(self, key, record, *, expected):
        return self._store.commit(self.grant, key, record)

    def expansion(self, plan, create):
        entries = plan["expansions"]
        saved = [self._store.expand(self.grant, entry["depends_on"]) for entry in entries]
        generated = create() if any(not part for part in saved) else {"items": [], "blocked": []}
        for entry, part in zip(entries, saved):
            parent = entry["depends_on"]
            if not part:
                source = next(i for i in plan["items"] if i["position_key"] == parent)
                items = [profile_position(i, source, plan["model"]) for i in generated["items"] if parent in i["depends_on"]]
                if not items:
                    continue
                part = self._store.expand(self.grant, parent, {"items": items})
            self.expanded.extend(part["items"])
        return {"items": self.expanded, "blocked": generated["blocked"]}

    def summary(self, plan):
        rows = [self.progress(plan, item) for item in [*plan["items"], *self.expanded]]
        counts = Counter(row["state"] for row in rows)
        done = sum(counts[k] for k in TERMINAL)
        return {"planned": len(rows), "processed": done, "states": dict(counts),
                "state": "FINISHED" if done == len(rows) else "PARTIAL"}
