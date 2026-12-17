"""Sequential zero-slot profile work under the managed task's execution lock."""
from collections import Counter

from alpha_research.agents.model_contracts import ModelError
from alpha_research.application.profile_items import partition, index_rows, family_items
from alpha_research.application.profile_proposals import (
    prior_record, rule_proposal, object_proposal, verified_families,
)
from alpha_research.domain.profile_build import (
    RECEIPT_STATES, TERMINAL, ProfilePlanConflict, ProfileBuildRequest,
)
from alpha_research.knowledge.intelligence_contracts import (
    KnowledgeKey, KnowledgeVersionReader, KnowledgeReader, EvidencePublisher,
)
from typing import Protocol
from alpha_research.state.fingerprint import fingerprint_json


def _allow(usage, budget):
    return (not usage["blocked"] and not usage["unknown_usage_attempts"]
            and usage["attempts"] < budget["max_model_calls"]
            and usage["reported_tokens"] < budget["max_reported_tokens"])


class ProfileKnowledge(KnowledgeVersionReader, KnowledgeReader, Protocol):
    """Read frozen versions and first expected versions of newly expanded families."""


class ProfileBuilder:
    def __init__(self, state, reader: ProfileKnowledge, publisher: EvidencePublisher,
                 *, decisions, usage, check_stop):
        self.state, self.reader, self.publisher = state, reader, publisher
        self.decisions, self.usage, self.check_stop = decisions, usage, check_stop
        self.families = {}

    def run(self, plan, catalogs):
        self.check_stop()
        if fingerprint_json(catalogs) != plan["rows_sha256"]:
            raise ProfilePlanConflict("画像分区与冻结记录不一致")
        self.plan = plan
        self.request = ProfileBuildRequest.parse(plan["request"])
        self.parts = {ref: partition(source, catalogs[ref]) for ref, source in plan["sources"].items()}
        self.indexes = {ref: index_rows(rows) for ref, rows in catalogs.items()}
        self.records = {}
        self.accounted_attempts = 0
        self._execute(plan["items"])
        manifest = self.state.expansion(plan, self._expand)
        self._execute(manifest["items"])
        self.check_stop()
        return self._report([*plan["items"], *manifest["items"]], manifest["blocked"])

    def _expand(self):
        items, blocked = [], []
        for spec in self.plan["expansions"]:
            self.check_stop()
            ref, parent = spec["source"], spec["depends_on"]
            prev = self.records[parent]
            if prev["state"] not in ("PUBLISHED", "REUSED"):
                blocked.append({"source": ref, "reason": "TAXONOMY_NOT_PUBLISHED"})
                continue
            sha = prev["receipt"]["sha256"]
            families = self._families(ref, sha)
            if not families:
                blocked.append({"source": ref, "reason": "NO_FAMILIES"})
            items.extend(family_items(self.request, ref, self.parts[ref], self.indexes[ref], sha,
                                      families, self.reader, self.plan["model"]["sha256"], [parent]))
        for i, item in enumerate(items, len(self.plan["items"])):
            item["pack"] = i // self.request.maximum + 1
        return {"items": items, "blocked": blocked}

    def _families(self, ref, digest):
        if (ref, digest) not in self.families:
            self.families[ref, digest] = verified_families(self.reader, self.parts[ref], digest)
        return self.families[ref, digest]

    def _execute(self, items):
        for item in items:
            self.check_stop()
            key = KnowledgeKey(**item["key"])
            part = self.parts[item["source"]]
            if (key != KnowledgeKey.from_evidence(part["evidence"], key.kind, key.entity_id)
                    or item["item_id"] in self.records):
                raise ProfilePlanConflict("工作项身份不一致")
            progress = self.state.progress(self.plan, item)
            result = self._step(item, key, part, progress)
            self.records[item["item_id"]] = result
            if result.get("attempts_before") is not None:
                if result["attempts_before"] != self.accounted_attempts:
                    raise ProfilePlanConflict("工作项调用顺序与账本不一致")
                self.accounted_attempts += int(result.get("attempted", True))

    def _step(self, item, key, part, progress):
        state, action = progress["state"], item["action"]
        if state in TERMINAL or state == "BUDGET_PENDING":
            if "receipt" in progress:
                prior = prior_record(self.reader, key, progress["receipt"]["sha256"])
                if prior["evidence"] != part["evidence"]:
                    raise ProfilePlanConflict("画像发布回执与任务证据不一致")
            return progress
        if state == "PENDING":
            if action == "UNAVAILABLE":
                return self.state.checkpoint(item, progress, "UNAVAILABLE", reason=item["reason"])
            if any(self.records[dep]["state"] not in ("PUBLISHED", "REUSED") for dep in item["depends_on"]):
                return self.state.checkpoint(item, progress, "BLOCKED", reason="DEPENDENCY_UNAVAILABLE")
            usage = self.usage() if action == "BUILD" else None
            if usage and usage["attempts"] != self.accounted_attempts:
                raise ProfilePlanConflict("已有模型调用缺少原工作项，不能重新派发")
            if usage and not _allow(usage, self.plan["model"]["budget"]):
                return self.state.checkpoint(item, progress, "BUDGET_PENDING", reason="LIMIT_OR_UNKNOWN_USAGE")
            progress = self.state.checkpoint(item, progress, "INPUT_FROZEN",
                                             attempts_before=usage["attempts"] if usage else None)
        if action == "REUSE":
            record = prior_record(self.reader, key, item["expected"])
            if record["evidence"] != part["evidence"]:
                raise ProfilePlanConflict("复用版本与当前目录不一致")
        else:
            self.check_stop()
            decisions = None
            if action == "BUILD":
                usage = self.usage()
                if usage["attempts"] < progress["attempts_before"]:
                    raise ProfilePlanConflict("模型调用账本与工作项不一致")
                replay = (usage["attempts"] > progress["attempts_before"]
                          or progress["state"] != "INPUT_FROZEN")
                if not replay and not _allow(usage, self.plan["model"]["budget"]):
                    raise ProfilePlanConflict("模型用量待核验")
                decisions = self.decisions(item, replay)
            try:
                record = self._proposal(part, item, key, decisions)
            except ProfilePlanConflict:
                raise
            except (ValueError, KeyError, TypeError, ModelError):
                self.check_stop()
                if self.usage()["blocked"]:
                    raise ProfilePlanConflict("模型调用状态未决，保留原工作项等待核验")
                return self.state.checkpoint(item, progress, "FAILED", reason="INVALID_OR_UNAVAILABLE_DECISION",
                    attempted=action == "BUILD" and self.usage()["attempts"] > progress["attempts_before"])
            if action == "BUILD":
                lineage = record["body"].get("discovery", record["body"])["lineage"]
                if lineage["context_sha256"] != item["input_sha256"]:
                    raise ProfilePlanConflict("模型决策输入摘要不一致")
                if progress["state"] == "INPUT_FROZEN":
                    progress = self.state.checkpoint(item, progress, "DECISION_RECORDED", decision=lineage)
                elif progress.get("decision") != lineage:
                    raise ProfilePlanConflict("模型决策回执不一致")
        return self._publish(item, key, progress, record)

    def _proposal(self, part, item, key, decisions):
        if item["stage"].endswith("_taxonomy"):
            return rule_proposal(self.reader, self.plan, part, item, key, decisions)
        ref = item["source"]
        family = (self._families(ref, item["taxonomy_sha256"])[key.entity_id]
                  if item["stage"] == "family_semantics" else None)
        return object_proposal(self.reader, self.plan, part, item, key, self.indexes[ref], decisions, family)

    def _publish(self, item, key, progress, record):
        self.check_stop()
        digest = fingerprint_json(record)
        if progress["state"] != "PROPOSAL_READY":
            progress = self.state.checkpoint(item, progress, "PROPOSAL_READY", proposal_sha256=digest)
        if progress["proposal_sha256"] != digest:
            raise ProfilePlanConflict("恢复时画像提案已变化")
        self.check_stop()
        receipt = self.publisher.publish(key, record, expected=item["expected"])
        if receipt["sha256"] != digest:
            raise ProfilePlanConflict("发布摘要与提案不一致")
        status = RECEIPT_STATES[receipt["status"]]
        if status != "CONFLICT" and record["body"].get("evaluation") == "UNKNOWN":
            status = "UNKNOWN"
        coverage = record["body"].get("classified_profiles", {}).get("coverage")
        return self.state.checkpoint(item, progress, status, receipt=receipt, coverage=coverage)

    def _report(self, items, blocked):
        plan = self.plan
        usage = self.usage()
        budget = plan["model"]["budget"]
        exceeded = (usage["reported_tokens"] > budget["max_reported_tokens"]
                    or usage["attempts"] > budget["max_model_calls"])
        rows = list(self.records.values())
        if self.accounted_attempts != usage["attempts"]:
            raise ProfilePlanConflict("工作项回执与模型账本不一致")
        states = Counter(r["state"] for r in rows)
        known = states["PUBLISHED"] + states["REUSED"]
        pending = states["BUDGET_PENDING"]
        unknown = usage["unknown_usage_attempts"] or usage["blocked"]
        incomplete = (pending or unknown or exceeded or blocked or plan["missing_partitions"] or plan["blockers"]
                      or states["BLOCKED"] or states["FAILED"] or states["UNAVAILABLE"])
        status = ("CONFLICT" if states["CONFLICT"] else "PARTIAL" if incomplete else
                  "PUBLISHED" if any(r.get("receipt", {}).get("status") == "PUBLISHED" for r in rows)
                  else "UNCHANGED")
        summary = self.state.summary(plan)
        semantic = [self.records[i["item_id"]] for i in items if i["stage"].endswith("_semantics")]
        return {**summary, "plan_id": plan["plan_id"], "plan_sha256": plan["state_sha256"], "status": status,
                "action": items[0]["action"] if len(items) == 1 else "MULTIPLE",
                "targets_total": plan["targets_total"], "dataset_count": plan["dataset_count"],
                "sample_count": sum(len(i["sample_ids"]) for i in items if i["stage"].endswith("_taxonomy")),
                "coverage": rows[0].get("coverage") if len(items) == 1 and not states["CONFLICT"] else None,
                "proposed": known, "unknown": states["UNKNOWN"], "pending": pending,
                "reused": sum(r["action"] == "REUSE" and r["state"] in ("REUSED", "UNKNOWN") for r in rows),
                "rebound": sum(r["action"] == "REBIND" and r["state"] in ("PUBLISHED", "REUSED", "UNKNOWN")
                               for r in rows),
                "conflict": states["CONFLICT"], "failed": states["FAILED"], "unavailable": states["UNAVAILABLE"],
                "blocked": states["BLOCKED"] + len(blocked), "blocked_expansions": blocked,
                "semantic_total": len(semantic), "semantic_evaluated": sum(r["state"] in
                    ("UNKNOWN", "PUBLISHED", "REUSED") for r in semantic),
                "semantic_usable": sum(r["state"] in ("PUBLISHED", "REUSED") for r in semantic),
                "issues": [{"stage": i["stage"], "key": i["key"], "state": r["state"], "reason": r.get("reason")}
                           for i, r in zip(items, rows) if r["state"] not in ("UNKNOWN", "PUBLISHED", "REUSED")][:100],
                "missing_partitions": plan["missing_partitions"], "blockers": plan["blockers"],
                "effective_budget": budget, "budget_status": ("EXCEEDED" if exceeded else "UNKNOWN" if unknown
                                                              else "EXHAUSTED" if pending else "WITHIN"),
                "model_calls": usage["attempts"], "reported_tokens": usage["reported_tokens"],
                "unknown_usage_attempts": usage["unknown_usage_attempts"]}
