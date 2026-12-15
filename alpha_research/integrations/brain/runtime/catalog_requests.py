"""Exact metadata request identity and its canonical snapshot location."""

from dataclasses import dataclass
from pathlib import Path
from alpha_research.integrations.brain.common import PlatformError, _component
from alpha_research.integrations.brain.runtime.settings import SimulationSettings


@dataclass(frozen=True)
class CatalogQuery:
    endpoint: str
    rows_key: str
    relative: Path
    expected: dict
    parameters: dict
    label: str
    scope: dict | None = None

    @classmethod
    def create(cls, command, params, origin):
        if command == "get_operators":
            return cls(
                "/operators",
                "operators",
                Path("catalogs/operators.json"),
                {"source": origin + "/operators"},
                {},
                "算子目录",
            )
        if command == "get_dataset_details":
            dataset = _component(params.get("dataset_id"), "Dataset ID")
            endpoint = "/data-sets/" + dataset
            return cls(
                endpoint,
                "rows",
                Path("dataset_details") / (dataset + ".json"),
                {"source": origin + endpoint, "dataset": dataset},
                {},
                "数据集详情",
            )
        if command not in {"get_datasets", "get_datafields"}:
            raise PlatformError("unsupported catalog request")
        scope = SimulationSettings.scope(params)
        scoped_path = Path(scope["region"], str(scope["delay"]), scope["universe"])
        dataset = (
            _component(params.get("dataset_id"), "Dataset ID")
            if command == "get_datafields"
            else None
        )
        endpoint = "/data-fields" if dataset else "/data-sets"
        expected = {
            "region": scope["region"],
            "delay": scope["delay"],
            "universe": scope["universe"],
            "instrument_type": scope["instrumentType"],
            "source": origin + endpoint,
        }
        if dataset:
            expected["dataset"] = dataset
        return cls(
            endpoint,
            "fields" if dataset else "rows",
            Path("fields") / scoped_path / f"{dataset}.json"
            if dataset
            else Path("catalogs") / scoped_path / "datasets.json",
            expected,
            {**scope, "dataset.id": dataset} if dataset else scope,
            f"字段目录 {dataset}" if dataset else "数据集目录",
            scope,
        )
