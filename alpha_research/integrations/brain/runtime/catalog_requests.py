"""Exact metadata request identity."""

from dataclasses import dataclass
from alpha_research.integrations.brain.common import PlatformError, path_component
from alpha_research.integrations.brain.runtime.settings import SimulationSettings


@dataclass(frozen=True)
class CatalogQuery:
    endpoint: str
    rows_key: str
    expected: dict
    parameters: dict
    scope: dict | None = None

    @classmethod
    def create(cls, command, params, origin):
        if command == "get_themes":
            if params:
                raise PlatformError("only the complete theme catalog may be requested")
            return cls(
                "/themes", "themes",
                {"source": origin + "/themes"}, {},
            )
        if command == "get_operators":
            return cls(
                "/operators",
                "operators",
                {"source": origin + "/operators"},
                {},
            )
        if command not in {"get_datasets", "get_datafields"}:
            raise PlatformError("unsupported catalog request")
        scope = SimulationSettings.scope(params)
        dataset = (
            path_component(params.get("dataset_id"), "Dataset ID")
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
            expected,
            {**scope, "dataset.id": dataset} if dataset else scope,
            scope,
        )
