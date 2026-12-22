"""Resolve exact targets and work items using only prepared, retained local catalogs."""
from typing import Protocol

from alpha_research.agents.governance import ModelCallPolicy
from alpha_research.agents.registry import load_role_profile, select_registered_backends, assert_live_model_routes
from alpha_research.application.profile_build_state import check_plan
from alpha_research.domain.catalog import dataset_category
from alpha_research.domain.profile_build import MODEL_TASK, ProfilePlanConflict, dataset_targets, startable
from alpha_research.domain.profile_semantic_schema import TASKS
from alpha_research.application.profile_items import (
    partition, index_rows, taxonomy_item, semantic_item, families_for, family_items,
)
from alpha_research.domain.research_contract import RESEARCH_CONTRACT_VERSION
from alpha_research.integrations.model.prompts import TASK_INSTRUCTIONS, KNOWLEDGE_POLICY
from alpha_research.integrations.model.prompt_layout import PROMPT_LAYOUT_VERSION
from alpha_research.knowledge.intelligence_contracts import KnowledgeKey, KnowledgeReader
from alpha_research.knowledge.taxonomy_query import TaxonomyQuery
from alpha_research.state.fingerprint import fingerprint_json


class ProfilePlanStore(Protocol):
    def save_once(self, request, identity, model, build) -> dict: ...


class PlanningCatalog(Protocol):
    def identity(self) -> tuple: ...
    def current(self, scope) -> dict: ...
    def fields(self, scope, dataset_id) -> dict: ...
    def read_verified_catalog(self, evidence) -> list: ...


def model_contract(request, snapshot):
    policy = ModelCallPolicy(snapshot["config"]["model_governance"])
    profile = select_registered_backends(load_role_profile(), snapshot["registry"],
        assignments={"research_lead": request.lead, "research_executor": request.executor})
    assert_live_model_routes(profile)
    selection = {**request.roles, "profile_sha256": fingerprint_json(profile)}
    budget = {"max_model_calls": min(request.max_model_calls, policy.model_call_limit or request.max_model_calls),
              "max_reported_tokens": min(request.max_reported_tokens,
                                         policy.reported_token_limit or request.max_reported_tokens)}
    contract = {"selection": selection, "input_schema": "profile_items_v2",
                "instructions": {t: TASK_INSTRUCTIONS[t] for t in (MODEL_TASK, *TASKS.values())}, "knowledge_policy": KNOWLEDGE_POLICY,
                "prompt_layout": PROMPT_LAYOUT_VERSION, "governance": policy.values,
                "registry_sha256": fingerprint_json(snapshot["registry"]),
                "research_contract_version": RESEARCH_CONTRACT_VERSION}
    return {"selection": selection, "sha256": fingerprint_json(contract), "budget": budget}


READ_ERRORS = (OSError, ValueError, KeyError, RuntimeError, TypeError)


def _blocked(reason, *, missing=False, total=None):
    return {"status": "UNRESOLVED", "targets_total": total, "members_by_partition": {},
            "planned_items": 0, "reusable_items": 0, "missing_items": None,
            "estimated_model_calls": 0, "missing_partitions": ["dataset_scope_catalog"] if missing else [],
            "blockers": [reason]}


def preview_report(plan):
    public = ("plan_id", "status", "targets_total", "members_by_partition", "planned_items",
              "reusable_items", "missing_items", "estimated_model_calls", "missing_partitions",
              "blockers", "field_count", "dataset_count", "pending_family_partitions", "pack_count",
              "estimated_call_upper_bound", "budget_pending", "actions", "stage_counts")
    items = plan.get("items", [])
    item = items[0] if len(items) == 1 else {}
    return {**{name: plan.get(name) for name in public}, "plan_sha256": plan.get("state_sha256"),
            "effective_budget": plan["model"]["budget"], "mode": plan["request"]["mode"],
            "catalog_sha256": plan.get("sources", {}).get("scope", {}).get("sha256"),
            "expected": item.get("expected"), "action": item.get("action", "MULTIPLE"),
            "sample_count": sum(len(i["sample_ids"]) for i in items if i["stage"].endswith("_taxonomy")),
            "impact": [{k: i.get(k) for k in ("stage", "key", "expected", "action", "reason", "pack")}
                       for i in items[:100]], "impact_truncated": len(items) > 100,
            "uncategorized_count": plan.get("uncategorized_count"), "coverage": plan.get("coverage")}


def _identity(catalog):
    namespace, origin = catalog.identity()
    return {"account_namespace": namespace, "origin": origin}


def _verified(catalog, scope, identity, dataset=None):
    part = catalog.fields(scope, dataset) if dataset else catalog.current(scope)
    source = {**part["evidence"], "retained": True}
    if (source["scope"] != scope or source["kind"] != ("field_catalog" if dataset else "dataset_scope_catalog")
            or source.get("dataset_id") != dataset or any(source[k] != v for k, v in identity.items())
            or source["sha256"] != part["snapshot_sha256"]
            or catalog.read_verified_catalog(source) != part["rows"]):
        raise ProfilePlanConflict("当前目录与归档不一致")
    return source, part["rows"]


def _prior_rows(catalog, saved, source, cache):
    if saved["status"] != "AVAILABLE" or saved["record"]["evidence"] == source:
        return None
    evidence = saved["record"]["evidence"]
    digest = fingerprint_json(evidence)
    if digest not in cache:
        cache[digest] = index_rows(catalog.read_verified_catalog(evidence))
    return cache[digest]


class ProfilePlanner:
    def __init__(self, store: ProfilePlanStore, catalog: PlanningCatalog, knowledge: KnowledgeReader):
        self.store, self.catalog, self.knowledge = store, catalog, knowledge

    def preview(self, request, snapshot):
        identity = _identity(self.catalog)
        model = model_contract(request, snapshot)
        if not identity["account_namespace"]:
            return preview_report({"plan_id": request.operation_id, "request": request.payload(),
                                   "model": model, **_blocked("CATALOG_NOT_PREPARED", missing=True)})
        plan = self.store.save_once(request, identity, model, lambda: self._build(request, identity, model))
        return preview_report(plan)

    def _build(self, request, identity, model):
        from collections import Counter
        try:
            source, rows = _verified(self.catalog, request.scope, identity)
            index = index_rows(rows)
        except READ_ERRORS:
            return _blocked("CATALOG_NOT_PREPARED", missing=True)
        if not rows:
            return _blocked("EMPTY_CATALOG", total=0)
        selected = dataset_targets(request.target, rows)
        sources, catalogs = {"scope": source}, {"scope": rows}
        items, missing, blockers, expansions, cache = [], [], [], [], {}
        members, coverage = {}, None
        stages, target = request.stages, request.target
        explicit = {g["dataset_id"]: g["field_ids"] for g in target.get("fields", [])}
        needs_fields = any(s in stages for s in ("field_semantics", "field_taxonomy", "family_semantics"))
        if "dataset_taxonomy" in stages:
            ref, kind = "scope", "scope_dataset_taxonomy"
            if target["kind"] == "category":
                ref, kind = "category", "category_taxonomy"
                sources[ref] = {**source, "kind": "dataset_catalog", "category_id": target["category_id"]}
                catalogs[ref] = [index[i] for i in selected]
            try:
                item, _, view = self._rules(request, "dataset_taxonomy", kind, ref,
                                            partition(sources[ref], catalogs[ref]), cache)
                items.append(item)
                coverage = view.get("classified_profiles", {}).get("coverage")
            except READ_ERRORS:
                blockers.append("DATASET_RULES_UNAVAILABLE")
        if "dataset_semantics" in stages:
            self._objects(request, "dataset_semantics", "scope", source, index, selected, model, cache, items)
        for dataset in selected if needs_fields else []:
            ref = "fields/" + dataset
            try:
                evidence, fields = _verified(self.catalog, request.scope, identity, dataset)
                by_id = index_rows(fields)
            except READ_ERRORS:
                missing.append(dataset)
                members[dataset] = None
                continue
            sources[ref], catalogs[ref] = evidence, fields
            part = partition(evidence, fields)
            ids = explicit.get(dataset, sorted(by_id))
            if not set(ids) <= by_id.keys():
                raise ValueError("字段不属于所选 Dataset")
            if not ids:
                blockers.append("EMPTY_FIELDS/" + dataset)
            if ids and ("field_taxonomy" in stages or "family_semantics" in stages or target["kind"] == "family"):
                try:
                    ids = self._field_rules(request, ref, part, by_id, ids, items, expansions, model, cache, blockers)
                except ProfilePlanConflict:
                    if target["kind"] == "family":
                        raise
                    blockers.append("FAMILY_DEPENDENCY/" + dataset)
                except READ_ERRORS:
                    if target["kind"] == "family":
                        raise ProfilePlanConflict("无法核验所选字段族")
                    blockers.append("FIELD_RULES_UNAVAILABLE/" + dataset)
            members[dataset] = len(ids)
            if "field_semantics" in stages:
                self._objects(request, "field_semantics", ref, evidence, by_id, ids, model, cache, items)
        for i, item in enumerate(items):
            item["pack"] = 1 + i // request.maximum
        actions = Counter(i["action"] for i in items)
        calls = actions["BUILD"]
        upper = calls + len(expansions) * 256
        budget_pending = max(0, calls - model["budget"]["max_model_calls"])
        if actions["UNAVAILABLE"]:
            blockers.append("UNAVAILABLE_OBJECTS")
        status = ("UNRESOLVED" if len(items) == actions["UNAVAILABLE"] else
                  "PARTIAL" if missing or blockers or budget_pending else "READY")
        count = None if missing else sum(members.values())
        return {"status": status, "targets_total": count if needs_fields else len(selected),
                "members_by_partition": members if needs_fields else {"scope": len(selected)},
                "dataset_count": len(selected), "field_count": count if needs_fields else None,
                "member_ids": selected, "rows_sha256": fingerprint_json(catalogs), "sources": sources,
                "items": items, "expansions": expansions, "pending_family_partitions": len(expansions),
                "uncategorized_count": sum(not dataset_category(index[i].get("category")) for i in selected),
                "coverage": coverage, "planned_items": len(items), "actions": dict(actions),
                "stage_counts": dict(Counter(i["stage"] for i in items)),
                "pack_count": (len(items) + request.maximum - 1) // request.maximum,
                "reusable_items": actions["REUSE"] + actions["REBIND"],
                "missing_items": len(items) - actions["REUSE"] - actions["REBIND"],
                "estimated_model_calls": calls, "estimated_call_upper_bound": upper,
                "budget_pending": budget_pending, "missing_partitions": missing, "blockers": blockers}

    def _objects(self, request, stage, ref, evidence, rows, ids, model, cache, items):
        from alpha_research.application.profile_items import base_item
        for entity_id in ids:
            key = KnowledgeKey.from_evidence(evidence, stage, entity_id)
            try:
                saved = self.knowledge.latest(key)
                old = _prior_rows(self.catalog, saved, evidence, cache)
                item = semantic_item(request, stage, key, ref, evidence, rows, saved, model["sha256"], old_rows=old)
            except READ_ERRORS:
                item = base_item(request, stage, key, ref, None, "UNAVAILABLE", {},
                                 reason="INPUT_OR_PRIOR_UNAVAILABLE", sample_ids=[])
            items.append(item)

    def _rules(self, request, stage, kind, ref, part, cache):
        key = KnowledgeKey.from_evidence(part["evidence"], kind, "default")
        saved = self.knowledge.latest(key)
        old = _prior_rows(self.catalog, saved, part["evidence"], cache)
        if old is not None:
            prior = partition(saved["record"]["evidence"], list(old.values()))
            if TaxonomyQuery.project(prior, kind, saved)["taxonomy_status"] != "PROPOSED":
                raise ValueError("invalid prior rules")
        view = TaxonomyQuery.project(part, kind, saved)
        return taxonomy_item(request, stage, key, ref, part, saved, view), saved, view

    def _field_rules(self, request, ref, part, rows, ids, items, expansions, model, cache, blockers):
        source = part["evidence"]
        dataset, target = source["dataset_id"], request.target
        dependencies = []
        if "field_taxonomy" in request.stages:
            item, saved, _ = self._rules(request, "field_taxonomy", "dataset_taxonomy", ref, part, cache)
            items.append(item)
            if "family_semantics" not in request.stages:
                return ids
            dependencies = [item["item_id"]]
            if item["action"] != "REUSE":
                expansions.append({"source": ref, "depends_on": item["item_id"]})
                return ids
        else:
            saved = self.knowledge.latest(KnowledgeKey.from_evidence(source, "dataset_taxonomy", "default"))
        families = families_for(part, saved)
        if target["kind"] == "family":
            if target["taxonomy_sha256"] != saved["sha256"] or target["family_id"] not in families:
                raise ProfilePlanConflict("字段族或分类版本已变化，请重新选择")
            family = families[target["family_id"]]
            families, ids = {target["family_id"]: family}, family["member_ids"]
        if not families:
            blockers.append("NO_FAMILIES/" + dataset)
        if "family_semantics" in request.stages:
            items.extend(family_items(request, ref, part, rows, saved["sha256"], families, self.knowledge,
                                      model["sha256"], dependencies))
        return ids


def admit_profile_plan(store, catalog, task, selection, snapshot, task_id, *, existing=False):
    plan = store.load(task.profile_plan, task.plan_sha256)
    request = check_plan(plan, task_id, task.plan_sha256)
    if (not startable(plan["status"], task.accept_partial) or request.scope != task.scope
            or plan["identity"] != _identity(catalog) or plan["model"]["selection"] != selection):
        raise ProfilePlanConflict("画像计划范围、账号、授权或模型选择已变化，请重新预览")
    if existing:
        return
    if plan["model"] != model_contract(request, snapshot):
        raise ProfilePlanConflict("画像模型或治理配置已变化，请重新预览")
    try:
        for ref, original in plan["sources"].items():
            if ref == "category":
                continue
            source, _ = _verified(catalog, request.scope, plan["identity"], original.get("dataset_id"))
            if source != original:
                raise ProfilePlanConflict("目录已变化")
    except READ_ERRORS as exc:
        raise ProfilePlanConflict("画像目录证据不可读或已变化，请重新预览") from exc
