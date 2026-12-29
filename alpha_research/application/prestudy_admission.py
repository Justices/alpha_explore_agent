"""Freeze a parent authorization once and admit only explicitly approved targets."""

import json
import re

from alpha_research.domain.inline_secrets import refuse_inline_secrets
from alpha_research.domain.prestudy import prestudy_manifest
from alpha_research.domain.profile_build import ProfilePlanConflict, operation_id
from alpha_research.domain.research_contract import RESEARCH_CONTRACT_VERSION
from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.workflows.regular.field_probe_plan import PLAN_CONTRACT, diagnostic_policy


def _manifest(payload):
    refuse_inline_secrets(payload)
    spec = dict(payload)
    if "gap_sha256" in spec or "gap_target" in spec:
        digest = spec.pop("gap_sha256", None)
        if not (isinstance(digest, str) and re.fullmatch("[a-f0-9]{64}", digest)
                and spec.pop("gap_target", None) and spec.pop("gap_conditions", None)
                and isinstance(spec.pop("gap_observations", None), list)):
            raise ValueError("补测缺少已确认的目标或缺口摘要")
    return prestudy_manifest(spec)


def _match(plan, declared):
    # A window is an instruction to resolve once. Its resolved fields alone
    # cannot prove equivalence to an explicit list, or to another window.
    frozen = plan.get("admission", {})
    if (plan.get("kind") != "prestudy" or plan.get("input_sha256") != fingerprint_json(plan.get("input"))
            or frozen.get("version", 1) != 1 or frozen.get("category", "prestudy-fields") != "prestudy-fields"
            or fingerprint_json(frozen.get("input", plan.get("input"))) != fingerprint_json(declared)):
        raise ProfilePlanConflict("操作标识已绑定其他字段预研计划，历史原件缺失时仅可核对回执")


def replay_prestudy(store, payload):
    if payload.get("mode") == "continue_admission":
        return None
    op = operation_id(payload.get("operation_id"))
    with store.planning(op) as source:
        plan = source.load()
    if plan:
        _match(plan, payload)
        return store.prestudy_receipt(op)
    receipt = store.prestudy_receipt(op)
    if receipt:
        if receipt["plan_id"] != op:
            raise TaskStorageError("OPERATION_CONFLICT")
        # A concurrent first submit committed between the two reads.
        with store.planning(op) as source:
            _match(source.load(), payload)
    return receipt


def _confirmed_targets(payload, plan):
    keys = {"operation_id", "plan_sha256", "target_operation_ids", "allow_brain_simulation", "mode"}
    requested = payload.get("target_operation_ids")
    if (set(payload) != keys or payload["allow_brain_simulation"] is not True
            or not isinstance(requested, list) or not requested
            or len({operation_id(k) for k in requested}) != len(requested)):
        raise ValueError("继续受理需要非重复目标、原计划摘要和明确授权")
    if (plan.get("kind") != "prestudy" or plan.get("plan_id") != payload["operation_id"]
            or not plan.get("state_sha256") or plan["state_sha256"] != payload["plan_sha256"]
            or not set(requested) <= {row["operation_id"] for row in plan["targets"]}):
        raise ProfilePlanConflict("目标或摘要不属于当前预研计划")
    return set(requested)


def _freeze(source, payload, manifest, configuration, command):
    targets = []
    for group in manifest["groups"]:
        dataset = group["dataset_id"]
        ref = "selection/" + dataset
        frozen = source.selection(manifest["scope"], dataset, ref, [name for name, _ in group["field_refs"]])
        if [[row["id"], fingerprint_json(row)] for row in json.loads(frozen.raw)] != group["field_refs"]:
            raise ProfilePlanConflict("字段定义与预研请求不一致")
        targets.append({"target_id": dataset, "dataset_id": dataset, "operation_id": group["task_id"],
                        "input_id": str(frozen.evidence_id), "source": ref,
                        "simulation_limit": group["max_simulations"]})
    policy = diagnostic_policy(configuration.get("field_diagnostics"), diagnostic_only=True)
    return source.save({
        "kind": "prestudy", "plan_id": manifest["operation_id"], "targets": targets, "request": manifest,
        "total_limit": manifest["max_simulations_total"], "slots": manifest.get("simulation_slots", 1),
        "ttl_days": policy["ttl_days"], "probe_contract": PLAN_CONTRACT,
        "execution_version": RESEARCH_CONTRACT_VERSION, "config_sha256": fingerprint_json(configuration),
        "config": configuration, "input": payload, "input_sha256": fingerprint_json(payload),
        **({"admission": {"input": command, "category": "prestudy-fields", "version": 1, "entry": "cli"}}
           if command is not None else {}),
        "gap_sha256": payload.get("gap_sha256"), "gap_target": payload.get("gap_target"),
        **({k: payload[k] for k in ("gap_conditions", "gap_observations")} if "gap_sha256" in payload else {}),
    })


def admit_prestudy(store, payload, configuration, workspace_id, prepare_fields, *, command=None):
    op = operation_id(payload.get("operation_id"))
    continuing = payload.get("mode") == "continue_admission"
    if not continuing:
        if command is not None:
            refuse_inline_secrets(command)
        replay = replay_prestudy(store, command or payload)
        if replay:
            return replay
        manifest = _manifest(payload)
        if prepare_fields:
            for group in manifest["groups"]:
                prepare_fields(dict(manifest["scope"], dataset_id=group["dataset_id"]))
    refuse_inline_secrets(configuration)
    with store.planning(op) as source:
        plan = source.load()
        if continuing:
            requested = _confirmed_targets(payload, plan)
        elif plan:
            _match(plan, command or payload)
            requested = set()
        else:
            plan = _freeze(source, payload, manifest, configuration, command)
            requested = {target["operation_id"] for target in plan["targets"]}

    current = store.prestudy_receipt(op)
    pending = {row["operation_id"] for row in current["tasks"] if not row["accepted"]}
    failures, created = {}, False
    for target in plan["targets"]:
        child = target["operation_id"]
        if child not in requested or child not in pending:
            continue
        if (plan.get("config_sha256") != fingerprint_json(configuration)
                or plan.get("probe_contract") != PLAN_CONTRACT
                or plan.get("execution_version") != RESEARCH_CONTRACT_VERSION):
            failures[child] = "PRESTUDY_CONFIGURATION_CHANGED"
            continue
        admission = {"plan_id": op, "target_id": target["target_id"], "plan_sha256": plan["state_sha256"]}
        try:
            with store.planning(op) as source:
                row = source.accept(admission, plan["config"], workspace_id)
        except TaskStorageError as error:
            failures[child] = error.code
        else:
            created |= row["new_admission"]
    for child, code in failures.items():
        # The attempt transaction has rolled back or its confirmation is missing.
        # Persist only if no concurrent acceptance now owns this target.
        store.record_failure(op, child, code)
    result = store.prestudy_receipt(op)
    for row in result["tasks"]:
        if not row["accepted"] and row["operation_id"] in failures:
            row["reason"] = failures[row["operation_id"]]
    return {**result, "new_admission": created}
