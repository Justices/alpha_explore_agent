"""Closed request, scope and transition contracts for managed profile construction."""
from dataclasses import asdict, dataclass
import re

from alpha_research.knowledge.intelligence_contracts import KnowledgeKey, digest_value
from alpha_research.state.fingerprint import fingerprint_json

STAGES = ("dataset_taxonomy", "dataset_semantics", "field_taxonomy", "family_semantics", "field_semantics")
STAGE_KINDS = {"dataset_taxonomy": {"scope_dataset_taxonomy", "category_taxonomy"},
               "field_taxonomy": {"dataset_taxonomy"}, "family_semantics": {"field_family_semantics"},
               "dataset_semantics": {"dataset_semantics"}, "field_semantics": {"field_semantics"}}
FAILURES = {"BLOCKED", "UNAVAILABLE", "FAILED"}
TERMINAL = FAILURES | {"CONFLICT", "PUBLISHED", "REUSED", "UNKNOWN"}
MODEL_TASK = "discover_data_taxonomy_v2"
MODES = ("build_missing", "reclassify", "rediscover", "rebuild_selected")
RECEIPT_STATES = {"PUBLISHED": "PUBLISHED", "UNCHANGED": "REUSED", "CONFLICT": "CONFLICT"}
ITEM_TRANSITIONS = {
    "PENDING": {"INPUT_FROZEN", "BUDGET_PENDING", "BLOCKED", "UNAVAILABLE"},
    "INPUT_FROZEN": {"DECISION_RECORDED", "PROPOSAL_READY", "REUSED"},
    "DECISION_RECORDED": {"PROPOSAL_READY"},
    "PROPOSAL_READY": frozenset(RECEIPT_STATES.values()) | {"UNKNOWN"},
}


class ProfilePlanConflict(ValueError):
    """The original preview can no longer authorize this operation."""


def operation_id(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{32}", value):
        raise ValueError("画像计划标识无效")
    return value


def profile_scope(region, delay, universe):
    if (type(delay) is not int or delay not in (0, 1)
            or any(not isinstance(v, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,120}", v)
                   for v in (region, universe))):
        raise ValueError("画像计划需要完整的 Region / Delay / Universe")
    return {"region": region, "delay": delay, "universe": universe}


def _id(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,120}", value):
        raise ValueError("画像对象标识无效")
    return value


def _ids(values):
    if not isinstance(values, list) or not values or len({_id(v) for v in values}) != len(values):
        raise ValueError("目标列表不能为空或包含重复标识")
    return sorted(values)


def checked_target(target):
    kind = target.get("kind") if isinstance(target, dict) else None
    keys = {"scope": set(), "category": {"category_id"}, "datasets": {"dataset_ids"},
            "fields": {"fields"}, "family": {"dataset_id", "family_id", "taxonomy_sha256"}}
    if not isinstance(kind, str) or kind not in keys or set(target) != keys[kind] | {"kind"}:
        raise ValueError("画像目标类型或参数无效")
    if kind == "category":
        _id(target["category_id"])
    if kind == "datasets":
        return {"kind": kind, "dataset_ids": _ids(target["dataset_ids"])}
    if kind == "family":
        _id(target["dataset_id"])
        digest_value(target["family_id"])
        digest_value(target["taxonomy_sha256"])
    if kind == "fields":
        groups = target["fields"]
        if not isinstance(groups, list) or any(not isinstance(g, dict) or set(g) != {"dataset_id", "field_ids"}
                                               for g in groups):
            raise ValueError("字段必须按所属 Dataset 指定")
        _ids([g["dataset_id"] for g in groups])
        return {"kind": kind, "fields": [{"dataset_id": g["dataset_id"], "field_ids": _ids(g["field_ids"])}
                                         for g in sorted(groups, key=lambda g: g["dataset_id"])]}
    return dict(target)


def dataset_targets(target, rows):
    from alpha_research.domain.catalog import dataset_category
    available = {row["id"] for row in rows}
    kind = target["kind"]
    if kind == "category":
        selected = {r["id"] for r in rows if dataset_category(r.get("category")) == target["category_id"]}
    elif kind == "fields":
        selected = {g["dataset_id"] for g in target["fields"]}
    elif kind == "datasets":
        selected = set(target["dataset_ids"])
    elif kind == "family":
        selected = {target["dataset_id"]}
    else:
        selected = available
    if not selected or not selected <= available:
        raise ValueError("所选目标不在当前范围目录中")
    return sorted(selected)


def check_stages(target, stages, mode):
    if (not isinstance(stages, list) or not stages or any(s not in STAGES for s in stages)
            or len(set(stages)) != len(stages)):
        raise ValueError("请选择不重复的画像建设阶段")
    permitted = {"scope": STAGES, "category": STAGES, "datasets": STAGES[1:],
                 "fields": ("field_semantics",), "family": ("family_semantics", "field_semantics")}
    if (not set(stages) <= set(permitted[target["kind"]])
            or mode == "reclassify" and any(not s.endswith("_taxonomy") for s in stages)):
        raise ValueError("建设阶段与目标或模式不一致")
    return [s for s in STAGES if s in stages]


@dataclass(frozen=True)
class ProfileBuildRequest:
    operation_id: str
    region: str
    delay: int
    universe: str
    stages: list
    target: dict
    mode: str
    maximum: int
    max_model_calls: int
    max_reported_tokens: int
    lead: str
    executor: str
    reason: str | None = None

    @property
    def scope(self):
        return profile_scope(self.region, self.delay, self.universe)

    @property
    def roles(self):
        return {"lead": self.lead, "executor": self.executor}

    @classmethod
    def parse(cls, payload):
        if not isinstance(payload, dict):
            raise ValueError("画像计划请求必须为 JSON 对象")
        fields = {"schema_version", "operation_id", "region", "delay", "universe", "target",
                  "stages", "mode", "maximum", "max_model_calls", "max_reported_tokens", "lead", "executor"}
        if payload.get("mode") == "rebuild_selected":
            fields.add("reason")
            reason = payload.get("reason")
            if not isinstance(reason, str) or not reason.strip() or len(reason) > 1000:
                raise ValueError("重建需要提供原因")
        if (set(payload) != fields or type(payload["schema_version"]) is not int
                or payload["schema_version"] != 1 or payload["mode"] not in MODES):
            raise ValueError("画像计划参数或模式无效")
        target = checked_target(payload["target"])
        stages = check_stages(target, payload["stages"], payload["mode"])
        operation_id(payload["operation_id"])
        profile_scope(payload["region"], payload["delay"], payload["universe"])
        if (any(type(payload[k]) is not int or payload[k] < 1
                for k in ("maximum", "max_model_calls", "max_reported_tokens"))
                or payload["maximum"] > 100):
            raise ValueError("规则样本上限为 1–100，调用及 token 预算必须为正整数")
        if any(not isinstance(payload[k], str) or not payload[k].strip() for k in ("lead", "executor")):
            raise ValueError("必须选择 Lead 与 Executor")
        return cls(target=target, stages=stages, **{k: payload[k] for k in fields - {"schema_version", "target", "stages"}})

    def payload(self):
        return {"schema_version": 1,
                **{k: v for k, v in asdict(self).items() if v is not None}}

    def command(self, digest, accept_partial=False):
        return ["cognition-data", "--region", self.region, "--delay", str(self.delay),
                "--universe", self.universe, "--profile-plan", self.operation_id,
                "--plan-sha256", digest_value(digest), "--allow-model-call",
                *(["--accept-partial"] if accept_partial else [])]


def validate_plan_start(payload):
    if (not isinstance(payload, dict) or set(payload) != {
            "workflow", "profile_plan_id", "plan_sha256", "operation_id", "lead", "executor",
            "allow_model_call", "accept_partial"}
            or payload["workflow"] != "data_cognition" or payload["allow_model_call"] is not True
            or type(payload["accept_partial"]) is not bool
            or operation_id(payload["operation_id"]) != payload["profile_plan_id"]):
        raise ValueError("请使用原画像计划和操作标识，明确授权模型调用")
    digest_value(payload["plan_sha256"])


def taxonomy_action(mode, status):
    if status not in ("PROPOSED", "STALE", "NOT_FOUND"):
        return "UNAVAILABLE"
    if mode in ("rediscover", "rebuild_selected"):
        return "BUILD"
    if status == "NOT_FOUND":
        return "UNAVAILABLE" if mode == "reclassify" else "BUILD"
    return "REUSE" if status == "PROPOSED" else "RECLASSIFY"


def item_id(plan_id, stage, key):
    return fingerprint_json([plan_id, stage, key.kind, key.payload()])


def validate_ready_item(plan, request):
    if (not plan["items"] or plan["planned_items"] != len(plan["items"])
            or plan["status"] == "READY" and (plan["missing_partitions"] or plan["blockers"])):
        raise ProfilePlanConflict("计划目标或未读清单不一致")
    digest_value(plan["rows_sha256"])
    digest_value(plan["model"]["sha256"])
    if plan["model"]["selection"] != {**request.roles, "profile_sha256": digest_value(
            plan["model"]["selection"]["profile_sha256"])}:
        raise ProfilePlanConflict("画像模型与请求不一致")
    if (plan["estimated_model_calls"] != sum(i["action"] == "BUILD" for i in plan["items"])
            or not plan["member_ids"] or plan["member_ids"] != sorted(set(plan["member_ids"]))):
        raise ProfilePlanConflict("画像调用或目标计数无效")
    seen = set()
    selected = set(plan["member_ids"])
    target = request.target
    explicit = {g["dataset_id"]: set(g["field_ids"]) for g in target.get("fields", [])}
    for i, item in enumerate(plan["items"]):
        stage = item["stage"]
        source = plan["sources"][item["source"]]
        key = KnowledgeKey(**item["key"])
        if (stage not in request.stages or key.kind not in STAGE_KINDS[stage]
                or key != KnowledgeKey.from_evidence(source, key.kind, key.entity_id)
                or key.scope != request.scope or source["retained"] is not True
                or item["pack"] != i // request.maximum + 1
                or key.dataset_id is not None and key.dataset_id not in selected
                or stage == "dataset_taxonomy" and (
                    key.category_id != target.get("category_id") or item["source"] != target["kind"])
                or stage == "dataset_semantics" and item["source"] != "scope"
                or key.kind in {"field_semantics", "dataset_taxonomy", "field_family_semantics"}
                and item["source"] != "fields/" + key.dataset_id
                or explicit and key.entity_id not in explicit.get(key.dataset_id, ())
                or target["kind"] == "family" and stage == "family_semantics"
                and key.entity_id != target["family_id"]
                or any(source[k] != v for k, v in plan["identity"].items())
                or item["item_id"] != item_id(request.operation_id, stage, key)
                or item["item_id"] in seen or not set(item["depends_on"]) <= seen
                or item["action"] not in ("BUILD", "REUSE", "REBIND", "RECLASSIFY", "UNKNOWN", "UNAVAILABLE")
                or request.mode == "reclassify" and item["action"] == "BUILD"):
            raise ProfilePlanConflict("画像工作项身份或授权不一致")
        digest_value(source["sha256"])
        digest_value(item["input_sha256"])
        if stage.endswith("_taxonomy") and item["action"] == "BUILD":
            ids = item["sample_ids"]
            if not 1 <= len(ids) <= request.maximum or ids != sorted(set(ids)):
                raise ProfilePlanConflict("画像分类样本无效")
        if item["expected"] is not None:
            digest_value(item["expected"])
        elif item["action"] in {"REBIND", "REUSE", "RECLASSIFY"}:
            raise ProfilePlanConflict("画像工作项缺少原版本")
        seen.add(item["item_id"])


def startable(status, accepted):
    return status == "READY" or status == "PARTIAL" and accepted is True
