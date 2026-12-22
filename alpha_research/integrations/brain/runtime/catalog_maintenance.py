"""Versioned catalog preparation and refresh independent of research capacity."""

from alpha_research.integrations.brain.common import PlatformError
from alpha_research.integrations.brain.runtime.catalog_requests import CatalogQuery
from alpha_research.integrations.brain.runtime.catalog_fetch import fetch_catalog
from alpha_research.integrations.brain.runtime.catalog_document import complete_document


class CatalogMaintenanceService:
    def __init__(self, *, transport, account_namespace, closing, setting_options=None):
        self.transport = transport
        self.account_namespace = account_namespace
        self.closing = closing
        self.setting_options = setting_options

    def fetch_complete(self, key, binding):
        """Database publication source. No file lookup, pinning, archival or writes."""
        if self.closing.is_set():
            raise PlatformError("shared runtime closing")
        origin = self.transport.origin
        namespace = self.account_namespace()
        if (binding.source_type != "LIVE" or binding.origin != origin
                or not namespace or binding.account_namespace != namespace):
            raise PlatformError("catalog account binding mismatch")
        if key.kind == "settings":
            if self.setting_options is None:
                raise PlatformError("settings source unavailable")
            payload = self.setting_options(include_schema=True)
            expected = {"source": origin + "/simulations"}
        else:
            command = {"operators": "get_operators", "datasets": "get_datasets",
                       "fields": "get_datafields", "themes": "get_themes"}[key.kind]
            params = key.scope()
            if key.dataset_id is not None:
                params["dataset_id"] = key.dataset_id
            query = CatalogQuery.create(command, params, origin)
            payload = {query.rows_key: fetch_catalog(self.transport, query)}
            if key.kind == "datasets":
                payload["scope"] = query.scope
            expected = query.expected
        if self.closing.is_set():
            raise PlatformError("shared runtime closing")
        return complete_document(key, payload, expected, namespace)
