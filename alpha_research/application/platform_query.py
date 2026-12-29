"""Open the account only for an explicitly authorized catalog refresh."""

from alpha_research.application.database import ResearchDatabases
from alpha_research.integrations.brain.runtime.database_account import DatabaseAccount


class PlatformQuery:
    """The diagnostic bridge cannot launch a research job or issue a simulation."""

    def __init__(self, account):
        self._databases = ResearchDatabases(roles=("READ",))
        self.account = account
        self.runtime = self

    def dispatch(self, command, params):
        from alpha_research.application.catalog_composition import open_catalog_queries
        from alpha_research.domain.catalog_storage import CatalogKey, CatalogStorageError
        from alpha_research.integrations.brain.catalog_error_codes import catalog_stage

        if command == "validate_simulation_settings":
            from alpha_research.integrations.brain.runtime.settings import SimulationSettings
            return SimulationSettings.validate(params["settings"])

        if command in ("get_platform_setting_options", "get_simulation_settings_schema", "readonly_probe_datasets",
                       "get_datasets", "get_dataset_details", "get_datafields", "get_operators", "get_themes"):
            if command in ("get_platform_setting_options", "get_simulation_settings_schema"):
                key = CatalogKey("settings")
            elif command in ("get_operators", "get_themes"):
                key = CatalogKey(command[4:])
            else:
                fields = command == "get_datafields"
                with catalog_stage("CATALOG_SCOPE"):
                    if command == "get_dataset_details" and not params.get("dataset_id"):
                        raise CatalogStorageError("INVALID_CATALOG_IDENTITY")
                    key = CatalogKey("fields" if fields else "datasets", params.get("region"), params.get("delay"),
                                     params.get("universe"), params.get("dataset_id") if fields else None)
            with catalog_stage("CATALOG_SNAPSHOT_READ"), open_catalog_queries(databases=self._databases) as reader:
                _, doc = reader.document(key)
            if command == "get_dataset_details":
                return next((row for row in doc[key.rows_key] if row.get("id") == params["dataset_id"]), None)
            if command == "get_simulation_settings_schema":
                return doc["simulation_settings_schema"]
            return doc if key.kind == "settings" else doc[key.rows_key]
        if command == "get_alpha_details":
            return self.account.alpha(params["alpha_id"])
        raise ValueError("Operation requires the database research service")

    def close(self):
        try:
            self.account.close()
        finally:
            self._databases.close()


def build_platform_query(*, credentials=None):
    return PlatformQuery(DatabaseAccount(credentials=credentials))
