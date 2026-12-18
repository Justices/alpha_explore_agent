"""Immutable Regular batch requests and captured input evidence."""

from dataclasses import InitVar, dataclass, field, replace
import json
from pathlib import Path
from uuid import uuid4

from alpha_research.agents.decisions import DecisionIdentity
from alpha_research.simulation.ports import CaseBinding
from alpha_research.workflows.regular.errors import ResearchError
from alpha_research.domain.field_selection import validate_selection, validate_missing_probes, field_refs
from alpha_research.state.fingerprint import canonical_json_text, fingerprint_json


_json = canonical_json_text


@dataclass(frozen=True)
class BatchOrigin:
    execution_id: str
    policy_ref: str
    policy_sha256: str
    budget_json: str

    def __post_init__(self):
        if not all(
            isinstance(value, str) and value
            for value in (self.execution_id, self.policy_ref, self.policy_sha256)
        ):
            raise ResearchError("batch origin requires execution and policy evidence")
        if not isinstance(json.loads(self.budget_json), dict):
            raise ResearchError("batch origin requires its admitted budget limits")

    def to_record(self):
        return {
            "execution_id": self.execution_id,
            "policy_ref": self.policy_ref,
            "policy_sha256": self.policy_sha256,
            "budget_snapshot": json.loads(self.budget_json),
        }


@dataclass(frozen=True)
class BatchSpec:
    objective: str
    dataset_id: str | None = None
    research_id: str = field(default_factory=lambda: "regular:" + uuid4().hex)
    diagnosis_id: str | None = None
    remedy_id: str | None = None
    allow_remedy_round_overrun: bool = False
    ppa_profile: bool = False
    field_pool_path: Path | None = None
    expected_category: str | None = None
    field_research: bool = False
    allow_diagnostic_simulations: bool = True
    prestudy_offset: int | None = None
    prestudy_count: int | None = None
    diagnostic_limit: int | None = None
    fixed_scope: InitVar[dict | None] = None
    scope_options: InitVar[dict | None] = None
    dataset_scope_proof: InitVar[dict | None] = None
    prior_research: InitVar[list | None] = None
    prestudy_fields: tuple | None = None
    missing_probes: tuple | None = None
    _scope_json: str = field(init=False, repr=False)
    _options_json: str = field(init=False, repr=False)
    _proof_json: str = field(init=False, repr=False)
    _prior_json: str = field(init=False, repr=False)

    def __post_init__(
        self, fixed_scope, scope_options, dataset_scope_proof, prior_research
    ):
        if not self.objective or not self.objective.strip() or not self.research_id:
            raise ResearchError("batch requires an objective and research identity")
        if (self.diagnosis_id is None) != (self.remedy_id is None):
            raise ResearchError(
                "a remedy batch requires both diagnosis and remedy identity"
            )
        for name in (
            "allow_remedy_round_overrun",
            "ppa_profile",
            "field_research",
            "allow_diagnostic_simulations",
        ):
            if type(getattr(self, name)) is not bool:
                raise ResearchError(f"{name} must be boolean")
        for name, value in (
            ("_scope_json", fixed_scope),
            ("_options_json", scope_options),
            ("_proof_json", dataset_scope_proof),
        ):
            if value is not None and not isinstance(value, dict):
                raise ResearchError("batch scope and evidence must be JSON objects")
            object.__setattr__(self, name, _json(value))
        if prior_research is not None and not isinstance(prior_research, list):
            raise ResearchError("prior research must be a list of evidence")
        object.__setattr__(self, "_prior_json", _json(prior_research))
        if self.diagnostic_only and (not self.field_research or not self.allow_diagnostic_simulations
                or self.ppa_profile or self.diagnosis_id or self.remedy_id or self.field_pool_path is not None
                or not self.dataset_id or not isinstance(fixed_scope, dict)
                or not all(fixed_scope.get(k) is not None for k in ("region", "delay", "universe"))
                or type(self.diagnostic_limit) is not int or not 1 <= self.diagnostic_limit <= 1200):
            raise ResearchError("field prestudy must be explicitly bounded and diagnostic-only")
        if self.diagnostic_only:
            try:
                object.__setattr__(self, "prestudy_fields", validate_selection(self.prestudy_offset, self.prestudy_count, self.prestudy_fields))
                object.__setattr__(self, "missing_probes", validate_missing_probes(
                    self.missing_probes, self.prestudy_fields, self.diagnostic_limit))
            except ValueError as exc:
                raise ResearchError("invalid field prestudy selection") from exc
        if self.field_pool_path is not None:
            object.__setattr__(
                self, "field_pool_path", Path(self.field_pool_path).resolve()
            )

    @property
    def diagnostic_only(self):
        return any(v is not None for v in (self.prestudy_offset, self.prestudy_count, self.diagnostic_limit, self.prestudy_fields, self.missing_probes))

    @property
    def scope_override(self):
        return json.loads(self._scope_json)

    @property
    def platform_options(self):
        return json.loads(self._options_json)

    @property
    def scope_proof(self):
        return json.loads(self._proof_json)

    @property
    def prior_findings(self):
        return json.loads(self._prior_json)


@dataclass(frozen=True)
class BatchContext:
    batch_dir: Path
    objective: str
    research_id: str
    dataset_id: str
    research_type: str
    scope_json: str
    platform_binding: CaseBinding
    dataset_selection_json: str
    fields_json: str
    operators: tuple[str, ...]
    operator_catalog_json: str
    started_at: str
    field_research: bool = False
    field_pool_ref: str | None = None
    field_research_version: int = 1
    prior_research_json: str = "[]"
    execution_group: int | None = None
    field_plan_ref: str | None = None
    field_plan_sha256: str | None = None
    execution_id: str | None = None
    policy_ref: str | None = None
    policy_sha256: str | None = None
    budget_json: str = "null"
    research_contract_version: int | None = None
    memory_account_namespace: str | None = None
    field_metadata_policy: str | None = None
    field_diagnostics_contract: str | None = None
    field_diagnostic_policy_json: str = "null"
    field_prestudy_json: str = "null"
    semantic_request_policy: str | None = None
    optional_cognition_json: str = "null"

    def __post_init__(self):
        object.__setattr__(self, "batch_dir", Path(self.batch_dir).resolve())
        if not all(
            isinstance(value, str) and value
            for value in (self.objective, self.research_id, self.dataset_id)
        ):
            raise ResearchError("batch context identity is incomplete")
        if (
            self.research_type not in {"REGULAR", "PPA"}
            or type(self.field_research) is not bool
            or type(self.field_research_version) is not int
            or self.field_research_version not in {1, 2, 3}
        ):
            raise ResearchError("batch research profile is invalid")
        scope = self.scope
        if not isinstance(scope, dict) or not all(
            key in scope for key in ("region", "delay", "universe")
        ):
            raise ResearchError("batch scope is incomplete")
        if type(scope["delay"]) is not int or scope["delay"] != 1:
            raise ResearchError("Regular batches require Delay 1")
        if not isinstance(self.fields, list) or not isinstance(
            self.operator_catalog, list
        ):
            raise ResearchError("batch catalogs must be captured lists")
        if self.execution_group is not None and (
            type(self.execution_group) is not int
            or self.execution_group < 1
            or not self.field_plan_ref
            or not self.field_plan_sha256
        ):
            raise ResearchError(
                "execution child requires its original field plan and group"
            )
        if self.memory_account_namespace is not None and (
                not isinstance(self.memory_account_namespace, str)
                or len(self.memory_account_namespace) != 64
                or any(c not in "0123456789abcdef" for c in self.memory_account_namespace)):
            raise ResearchError("invalid memory account namespace")
        if self.semantic_request_policy is not None and (
                self.semantic_request_policy != "independent_field_semantics_v2"
                or self.field_research_version != 3 or self.memory_account_namespace is None):
            raise ResearchError("invalid independent semantic request policy")
        if self.field_metadata_policy not in (None, "optional_enrichment_v1"):
            raise ResearchError("unknown field metadata policy")
        if self.field_diagnostics_contract not in (None, "catalog_field_profile_v1", "field_diagnostics_v2", "field_diagnostics_v3"):
            raise ResearchError("unknown field diagnostics contract")
        if self.field_diagnostics_contract is not None and self.memory_account_namespace is None:
            raise ResearchError("field diagnostics requires account identity")
        if self.field_diagnostics_contract in ("field_diagnostics_v2", "field_diagnostics_v3"):
            from alpha_research.workflows.regular.field_probe_plan import diagnostic_policy
            if self.field_diagnostic_policy is None or diagnostic_policy(self.field_diagnostic_policy, diagnostic_only=self.field_prestudy is not None) != self.field_diagnostic_policy:
                raise ResearchError("field diagnostic policy is missing or invalid")
        elif self.field_diagnostic_policy is not None:
            raise ResearchError("unexpected field diagnostic policy")
        if self.field_prestudy is not None:
            selection = self.field_prestudy
            if (not self.field_research or self.research_type != "REGULAR" or self.execution_group is not None
                    or self.field_diagnostics_contract != "field_diagnostics_v3"
                    or not isinstance(selection, dict)
                    or self.field_diagnostic_policy["production_reserve"] != 0
                    or not 1 <= self.field_diagnostic_policy["max_probes"] <= 1200):
                raise ResearchError("invalid frozen field prestudy selection")
            if set(selection) - {"missing_probes"} == {"mode", "fields", "selected_count", "available_count"}:
                try:
                    refs = field_refs(selection["fields"])
                    if "missing_probes" in selection:
                        validated = validate_missing_probes(selection["missing_probes"], refs, self.field_diagnostic_policy["max_probes"])
                        if not validated or list(validated) != selection["missing_probes"]:
                            raise ValueError("invalid frozen missing conditions")
                except ValueError as exc:
                    raise ResearchError("invalid frozen field references") from exc
                actual = tuple(sorted((row["id"], fingerprint_json(row)) for row in self.fields))
                if (selection["mode"] != "explicit" or refs != actual
                        or type(selection["selected_count"]) is not int or type(selection["available_count"]) is not int
                        or selection["selected_count"] != len(actual) or selection["available_count"] < len(actual)):
                    raise ResearchError("frozen explicit field definitions changed")
            elif (set(selection) != {"offset", "requested_count", "selected_count", "available_count"}
                    or any(type(v) is not int for v in selection.values())
                    or selection["offset"] < 0 or not 1 <= selection["requested_count"] <= 100
                    or selection["selected_count"] != len(self.fields)
                    or not 1 <= len(self.fields) <= selection["requested_count"]
                    or selection["offset"] + len(self.fields) > selection["available_count"]):
                raise ResearchError("invalid frozen field prestudy selection")
        if any((self.execution_id, self.policy_ref, self.policy_sha256)) and not all(
            (self.execution_id, self.policy_ref, self.policy_sha256)
        ):
            raise ResearchError(
                "batch execution and policy evidence must be bound together"
            )

    @property
    def field_prestudy(self):
        return json.loads(self.field_prestudy_json)

    @property
    def field_diagnostic_policy(self):
        return json.loads(self.field_diagnostic_policy_json)

    @property
    def scope(self):
        return json.loads(self.scope_json)

    @property
    def dataset_selection(self):
        return json.loads(self.dataset_selection_json)

    @property
    def fields(self):
        return json.loads(self.fields_json)

    @property
    def operator_catalog(self):
        return json.loads(self.operator_catalog_json)

    @property
    def prior_research(self):
        return json.loads(self.prior_research_json)

    @property
    def budget_snapshot(self):
        return json.loads(self.budget_json)

    @property
    def decision_identity(self):
        return DecisionIdentity.for_research(self.research_id, batch_dir=self.batch_dir, dataset_id=self.dataset_id)

    @property
    def optional_cognition(self):
        return json.loads(self.optional_cognition_json)

    @classmethod
    def from_record(cls, batch_dir, record, *, input_record=None):
        if not isinstance(record, dict):
            raise ResearchError("batch context is unreadable")
        if any(not isinstance(record.get(key), str) or not record[key]
               for key in ("platform_case_key", "platform_run_id")):
            raise ResearchError("batch context runner reference is missing")
        inputs = record if "fields" in record else input_record
        if not isinstance(inputs, dict):
            raise ResearchError("batch input evidence is unavailable")
        if (not {"objective", "research_id", "dataset_id", "research_type", "scope", "started_at"} <= record.keys()
                or not {"dataset_selection", "fields", "operators", "operator_catalog"} <= inputs.keys()):
            raise ResearchError("batch input evidence is incomplete")
        return cls(
            batch_dir=Path(batch_dir),
            objective=record["objective"],
            research_id=record["research_id"],
            dataset_id=record["dataset_id"],
            research_type=record["research_type"],
            scope_json=_json(record["scope"]),
            platform_binding=CaseBinding(
                record["platform_case_key"], record["platform_run_id"]
            ),
            dataset_selection_json=_json(inputs["dataset_selection"]),
            fields_json=_json(inputs["fields"]),
            operators=tuple(inputs["operators"]),
            operator_catalog_json=_json(inputs["operator_catalog"]),
            started_at=record["started_at"],
            field_research=record.get("field_research", False),
            field_research_version=inputs.get("field_research_version", 1),
            research_contract_version=record.get("research_contract_version"),
            field_pool_ref=inputs.get("field_pool_ref"),
            prior_research_json=_json(inputs.get("prior_research", [])),
            execution_group=record.get("execution_group"),
            field_plan_ref=record.get("field_plan_ref"),
            field_plan_sha256=record.get("field_plan_sha256"),
            execution_id=record.get("execution_id"),
            policy_ref=record.get("policy_ref"),
            policy_sha256=record.get("policy_sha256"),
            budget_json=_json(record.get("budget_snapshot")),
            memory_account_namespace=record.get("memory_account_namespace"),
            field_metadata_policy=record.get("field_metadata_policy"),
            semantic_request_policy=record.get("semantic_request_policy"),
            optional_cognition_json=_json(inputs.get("optional_cognition")),
            field_diagnostics_contract=record.get("field_diagnostics_contract"),
            field_diagnostic_policy_json=_json(record.get("field_diagnostic_policy")),
            field_prestudy_json=_json(record.get("field_prestudy")),
        )

    def to_record(self):
        record = {
            "objective": self.objective,
            "research_id": self.research_id,
            "dataset_id": self.dataset_id,
            "research_type": self.research_type,
            "scope": self.scope,
            "platform_case_key": self.platform_binding.case_key,
            "platform_run_id": self.platform_binding.run_id,
            "dataset_selection": self.dataset_selection,
            "fields": self.fields,
            "operators": list(self.operators),
            "operator_catalog": self.operator_catalog,
            "started_at": self.started_at,
            "field_research": self.field_research,
            "field_pool_ref": self.field_pool_ref,
            "prior_research": self.prior_research,
        }
        for name in (
            "execution_group",
            "field_plan_ref",
            "field_plan_sha256",
            "execution_id",
            "policy_ref",
            "policy_sha256",
            "research_contract_version",
            "memory_account_namespace",
            "field_diagnostics_contract",
            "field_metadata_policy",
            "semantic_request_policy",
        ):
            if getattr(self, name) is not None:
                record[name] = getattr(self, name)
        if self.optional_cognition is not None:
            record["optional_cognition"] = self.optional_cognition
        if self.field_diagnostic_policy is not None:
            record["field_diagnostic_policy"] = self.field_diagnostic_policy
        if self.field_prestudy is not None:
            record["field_prestudy"] = self.field_prestudy
        if self.budget_snapshot is not None:
            record["budget_snapshot"] = self.budget_snapshot
        if self.field_research_version != 1:
            record["field_research_version"] = self.field_research_version
        return record

    def child(self, batch_dir, *, group, plan_ref, plan_sha256):
        return replace(
            self,
            batch_dir=Path(batch_dir),
            field_research=False,
            execution_group=group,
            field_plan_ref=str(plan_ref),
            field_plan_sha256=plan_sha256,
        )


@dataclass(frozen=True)
class PreparedBatch:
    context: BatchContext
    prior_case_json: str
    probe_plan_json: str
    probe_request_json: str

    @property
    def prior_case(self):
        return json.loads(self.prior_case_json)

    @property
    def probe_plan(self):
        return json.loads(self.probe_plan_json)

    @property
    def probe_request(self):
        return json.loads(self.probe_request_json)


@dataclass(frozen=True)
class RecoveredDiagnostics:
    context: BatchContext
    results_json: str
    probe_plan_json: str

    @property
    def results(self):
        return json.loads(self.results_json)

    @property
    def probe_plan(self):
        return json.loads(self.probe_plan_json)
