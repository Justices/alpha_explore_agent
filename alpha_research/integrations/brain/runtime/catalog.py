"""Prepare catalogs on demand and retain each case's exact evidence version."""

from alpha_research.integrations.brain.common import PlatformError


class CatalogReader:
    def __init__(self, *, transport):
        self.transport = transport

    def settings_schema(self):
        response = self.transport.json(
            self.transport.request("OPTIONS", "/simulations")
        )
        try:
            schema = response["actions"]["POST"]["settings"]["children"]
        except (KeyError, TypeError) as exc:
            raise PlatformError(
                "platform simulation settings schema is unavailable"
            ) from exc
        if not isinstance(schema, dict):
            raise PlatformError("platform simulation settings schema is unreadable")
        return schema


    def setting_options(self, *, include_schema=False):
        schema = self.settings_schema()
        try:
            types = schema["instrumentType"]["choices"]
            regions = schema["region"]["choices"]["instrumentType"]
            delays = schema["delay"]["choices"]["instrumentType"]
            universes = schema["universe"]["choices"]["instrumentType"]
            neutral = schema["neutralization"]["choices"]["instrumentType"]
            rows = []
            for kind in types:
                kind = kind["value"]
                for region in regions[kind]:
                    region = region["value"]
                    for delay in delays[kind]["region"][region]:
                        rows.append(
                            {
                                "InstrumentType": kind,
                                "Region": region,
                                "Delay": delay["value"],
                                "Universe": [
                                    x["value"]
                                    for x in universes[kind]["region"][region]
                                ],
                                "Neutralization": [
                                    x["value"] for x in neutral[kind]["region"][region]
                                ],
                            }
                        )
        except (KeyError, TypeError, IndexError) as exc:
            raise PlatformError("platform scope choices are unreadable") from exc
        if not rows:
            raise PlatformError("platform scope choices are empty")
        result = {"instrument_options": rows, "total_combinations": len(rows)}
        if include_schema:
            result["simulation_settings_schema"] = schema
        return result
