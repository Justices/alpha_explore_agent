"""Validate expressions against the exact admitted field and operator snapshots."""

import math
from pathlib import Path
from alpha_research.integrations.brain.common import PlatformError
from alpha_research.integrations.brain.runtime.evidence import read_platform_json
from alpha_research.integrations.brain.runtime.settings import SimulationSettings
from alpha_research.expressions.validator import regular_operator_names, validate


class SimulationAdmission:
    def __init__(self, *, catalog, workspace, snapshots, origin):
        self.origin = origin
        self.catalog = catalog
        self.workspace = workspace
        self.snapshots = snapshots

    def admission_catalog(self, relative, expected, rows_key, label):
        root = self.workspace.require_case()
        ref_path = root / relative.with_suffix(".ref.json")
        reference = read_platform_json(ref_path)
        path = self.snapshots.path_for(relative)
        snapshot, digest, _ = self.snapshots.cached(path, expected, rows_key)
        if (
            not isinstance(reference, dict)
            or snapshot is None
            or reference.get("snapshot_ref") != str(path)
            or reference.get("sha256") != digest
        ):
            raise PlatformError(
                f"{label} snapshot changed or expired after research admission"
            )
        return snapshot

    def admit(self, request):
        settings = request["settings"]
        relative = (
            Path("fields")
            / settings["region"]
            / str(settings["delay"])
            / settings["universe"]
            / f"{request['dataset_id']}.json"
        )
        expected = {
            "region": settings["region"],
            "delay": settings["delay"],
            "universe": settings["universe"],
            "instrument_type": settings["instrument_type"],
            "dataset": request["dataset_id"],
            "complete": True,
        }
        snapshot = self.admission_catalog(
            relative,
            {**expected, "source": self.origin + "/data-fields"},
            "fields",
            "field",
        )
        metadata, fields = snapshot.get("metadata"), snapshot.get("fields")
        if (
            not isinstance(metadata, dict)
            or any(metadata.get(k) != v for k, v in expected.items())
            or not isinstance(fields, list)
            or metadata.get("count") != len(fields)
        ):
            raise PlatformError("exact-scope field snapshot is unavailable")
        operators = self.admission_catalog(
            Path("catalogs", "operators.json"),
            {"source": self.origin + "/operators"},
            "operators",
            "operator",
        ).get("operators")
        if not isinstance(operators, list) or not operators:
            raise PlatformError("operator snapshot is unavailable")
        names = regular_operator_names(operators)
        if not names:
            raise PlatformError("REGULAR operator scope evidence is unavailable")
        catalog = {}
        by_id = {}
        for row in fields:
            if not isinstance(row, dict) or not isinstance(row.get("id"), str):
                raise PlatformError("field snapshot is malformed")
            owner = row.get("dataset")
            owner = owner.get("id") if isinstance(owner, dict) else owner
            if (
                owner == request["dataset_id"]
                and row.get("type") in {"MATRIX", "VECTOR"}
                and row.get("description")
            ):
                catalog[row["id"]] = {"dataset": owner, "type": row["type"]}
                by_id[row["id"]] = row
        admissions = []
        for variant in request["variants"]:
            if (
                not isinstance(variant, dict)
                or variant.get("dataset", request["dataset_id"])
                != request["dataset_id"]
            ):
                raise PlatformError("simulation batch mixes Datasets")
            verdict = validate(
                variant.get("expression"),
                request["dataset_id"],
                catalog,
                names,
                operator_definitions=operators,
            )
            if verdict.get("verdict") != "PASS" or not verdict.get("fields"):
                raise PlatformError(
                    "expression failed local field or operator validation"
                )
            fields_used = [by_id[field] for field in verdict["fields"]]
            if (
                request.get("origin_alpha_id") or request["label"].startswith("probe_")
            ) and any(
                not isinstance(row.get("coverage"), (int, float))
                or isinstance(row.get("coverage"), bool)
                or not math.isfinite(row["coverage"])
                or not 0 <= row["coverage"] <= 1
                for row in fields_used
            ):
                raise PlatformError("field coverage evidence is unavailable")
            research = variant.get("research")
            required = (
                "idea",
                "data_rationale",
                "operator_rationale",
                "field_relationship",
                "settings_rationale",
                "expected_behavior",
                "failure_criterion",
            )
            if not isinstance(research, dict) or any(
                not isinstance(research.get(k), str) or not research[k].strip()
                for k in required
            ):
                raise PlatformError("pre-backtest research evidence is incomplete")
            admissions.append(
                {
                    "passed": True,
                    "dataset": request["dataset_id"],
                    "scope": {
                        "region": settings["region"],
                        "delay": settings["delay"],
                        "universe": settings["universe"],
                        "instrument_type": settings["instrument_type"],
                    },
                    "fields": fields_used,
                    "failures": [],
                    "validation": verdict,
                }
            )
        return admissions

    def validate_super(self, settings):
        if not isinstance(settings, dict):
            raise PlatformError("Super settings must be an object")
        regular = {
            key: settings.get(key)
            for key in (
                "instrument_type",
                "region",
                "universe",
                "delay",
                "decay",
                "neutralization",
                "truncation",
                "pasteurization",
                "unit_handling",
                "nan_handling",
                "language",
                "visualization",
                "test_period",
                "max_trade",
            )
        }
        SimulationSettings.validate(regular)
        if (
            set(settings)
            - set(regular)
            - {"selectionHandling", "selectionLimit", "componentActivation"}
        ):
            raise PlatformError("unsupported Super setting cannot be preserved")
        schema = self.catalog.settings_schema()
        for key in ("selectionHandling", "componentActivation"):
            rule = schema.get(key)
            choices = rule.get("choices") if isinstance(rule, dict) else None
            allowed = (
                {row.get("value") for row in choices if isinstance(row, dict)}
                if isinstance(choices, list)
                else set()
            )
            if settings.get(key) not in allowed:
                raise PlatformError(f"{key} is not a live supported Super setting")
        rule = schema.get("selectionLimit")
        limit = settings.get("selectionLimit")
        if (
            not isinstance(rule, dict)
            or type(limit) is not int
            or not isinstance(rule.get("minValue"), (int, float))
            or limit < rule["minValue"]
            or isinstance(rule.get("maxValue"), (int, float))
            and limit > rule["maxValue"]
        ):
            raise PlatformError("selectionLimit is not a live supported Super setting")
        combos = self.catalog.setting_options()["instrument_options"]
        if not any(
            row.get("InstrumentType") == regular["instrument_type"]
            and row.get("Region") == regular["region"]
            and row.get("Delay") == regular["delay"]
            and regular["universe"] in row.get("Universe", [])
            and regular["neutralization"] in row.get("Neutralization", [])
            for row in combos
        ):
            raise PlatformError("Super scope is not a live supported combination")
        return {"compatible": True, "entry_point": "native_super_runtime"}
