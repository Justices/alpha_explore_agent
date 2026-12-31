"""Use a single PostgreSQL catalog for planning, browsing and execution."""

from contextlib import nullcontext
from random import SystemRandom
from threading import Lock
from weakref import WeakValueDictionary

from alpha_research.domain.catalog_storage import CatalogKey, CatalogStorageError
from alpha_research.expressions.validator import ParseError, expression_fields
from alpha_research.simulation.matching import extract_expression
from alpha_research.workflows.optimization.source import validate_source_details
from alpha_research.workflows.regular.field_catalog import eligible_fields
from alpha_research.workflows.regular.scope import discover_regular_scope


class DatabaseCatalog:
    def __init__(self, queries, maintenance, account, *, sample=None):
        self._queries = queries
        self._maintenance = maintenance
        self.identify = account.account_namespace if account is not None else None
        self._refresh = account.catalog_maintenance if account is not None else None
        self._read_alpha = account.alpha if account is not None else None
        self._submitted = account.submitted if account is not None else None
        self._guard = Lock()
        self._preparing = WeakValueDictionary()
        self._sample = SystemRandom().sample if sample is None else sample

    def refresh(self, key):
        with self._maintenance() as service:
            return service.refresh(key, self._refresh)

    def document(self, key, *, prepare=False, choice=False):
        if prepare:
            if key.kind in ("fields", "datasets"):
                self.document(CatalogKey("settings"), prepare=True, choice=True)
            if key.kind == "fields":
                self.document(CatalogKey("datasets", key.region, key.delay, key.universe), prepare=True, choice=True)
            # Do not keep a transaction open across the external read. Other keys remain independent.
            with self._guard:
                lock = self._preparing.setdefault(key, Lock())
            with lock:
                with self._queries() as reader:
                    _, status = reader.status(key)
                if not status["catalog_fresh" if choice else "catalog_snapshot_fresh"]:
                    self.refresh(key)
        with self._queries() as reader:
            return reader.document(key, choice=choice)

    def call(self, operation, **params):
        if operation == "get_platform_setting_options":
            return self.document(CatalogKey("settings"), prepare=True)[1]
        if operation == "get_datasets":
            key = CatalogKey("datasets", params["region"], params["delay"], params["universe"])
            return self.document(key, prepare=True)[1]["rows"]
        raise ValueError("Unsupported catalog operation")

    def prepare_catalogs(self):
        for kind in ("settings", "operators"):
            self.document(CatalogKey(kind), prepare=True)

    def regular(self, request):
        scope = {key: request.get(key) for key in ("region", "delay", "universe", "category", "dataset_ids")}
        return discover_regular_scope(self, **scope)

    def fields(self, scope):
        key = CatalogKey("fields", scope["region"], scope["delay"], scope["universe"], scope["dataset_id"])
        version, doc = self.document(key, prepare=True)
        return version, doc["fields"]

    def prepare_profile(self, request, *, readonly=False):
        from alpha_research.domain.catalog import CatalogVersionChanged
        from alpha_research.domain.profile_build import checked_target, dataset_targets
        from alpha_research.state.fingerprint import fingerprint_json

        scope = {k: request[k] for k in ("region", "delay", "universe")}
        key = CatalogKey("datasets", **scope)
        target = checked_target(request.get("target", {"kind": "scope"}))
        partitions = {}
        missing = []
        # A local inspection reads one snapshot. A refresh must not hold a transaction across I/O.
        with self._queries() if readonly else nullcontext(self) as source:
            _, doc = source.document(key)
            digest = fingerprint_json(doc)
            if request.get("snapshot_sha256", digest if readonly else None) != digest:
                raise CatalogVersionChanged("目录版本已变化，请重新预览")
            datasets = dataset_targets(target, doc["rows"])
            if "target" in request:
                for dataset in datasets:
                    field_key = CatalogKey("fields", **scope, dataset_id=dataset)
                    try:
                        _, fields = source.document(field_key) if readonly else self.document(field_key, prepare=True)
                    except CatalogStorageError as exc:
                        if exc.code not in ("CATALOG_NOT_CURRENT", "CATALOG_NOT_FOUND", "CATALOG_NOT_OBSERVED"):
                            raise
                        missing.append(dataset)
                    else:
                        partitions[dataset] = fingerprint_json(fields)
            if not readonly and fingerprint_json(self.document(key)[1]) != digest:
                raise CatalogVersionChanged("准备字段期间目录版本已变化")
        return {"scope": scope, "catalog_sha256": digest, "targets_total": len(datasets),
                "field_partitions": partitions, "missing_partitions": missing,
                "status": "PARTIAL" if missing else "RETAINED"}

    def pool(self, scope):
        version, fields = self.fields(scope)
        eligible = eligible_fields(fields, scope["dataset_id"])
        if not eligible:
            raise CatalogStorageError("NO_ELIGIBLE_FIELDS")
        return version, eligible if len(eligible) <= 100 else self._sample(sorted(eligible), 100)

    def source(self, alpha_id, region):
        details = self._read_alpha(alpha_id)
        family, _ = validate_source_details(details, alpha_id, region)
        return dict(details, type=family)

    def super_scope(self, region, delay):
        settings = self.document(CatalogKey("settings"), prepare=True)[1]
        choices = [row for row in settings["instrument_options"] if row["InstrumentType"] == "EQUITY"
                   and row["Region"] == region and (delay is None or row["Delay"] == delay)]
        if not choices or not {"selectionHandling", "selectionLimit", "componentActivation"} <= set(
                settings["simulation_settings_schema"]):
            raise CatalogStorageError("SUPER_SCOPE_UNAVAILABLE")
        eligible = {}
        supported_delays = {row["Delay"] for row in choices}
        for item in self._submitted():
            if item.get("status") != "ACTIVE":
                continue
            scope = item.get("settings")
            if not isinstance(scope, dict) or not scope.get("region"):
                raise CatalogStorageError("SUPER_POOL_INCOMPLETE")
            if scope["region"] != region:
                continue
            if type(scope.get("delay")) is not int:
                raise CatalogStorageError("SUPER_POOL_INCOMPLETE")
            if scope["delay"] not in supported_delays:
                continue
            key = item.get("id")
            if not isinstance(key, str) or not key.strip():
                raise CatalogStorageError("SUPER_POOL_INCOMPLETE")
            row = {k: item.get(k) for k in ("id", "settings", "type", "is", "tags", "classifications")}
            if key in eligible and eligible[key] != row:
                raise CatalogStorageError("SUPER_POOL_INCOMPLETE")
            eligible[key] = row
        if not eligible:
            raise CatalogStorageError("SUPER_POOL_EMPTY")
        return {"eligible_alphas": list(eligible.values()), "supported_combinations": choices, "region": region, "delay": delay}

    def source_fields(self, source, *, dataset_id=None):
        try:
            required = expression_fields(extract_expression(source))
        except (ParseError, RecursionError) as exc:
            raise CatalogStorageError("SOURCE_DATASET_UNRESOLVED") from exc
        if not required:
            raise CatalogStorageError("SOURCE_DATASET_UNRESOLVED")
        scope = source["settings"]
        key = CatalogKey("datasets", scope["region"], scope["delay"], scope["universe"])
        datasets = self.document(key, prepare=True)[1]["rows"]
        matches = []
        for dataset in datasets:
            original = dataset["id"]
            if any(value is not None and value != original for value in (dataset_id, scope.get("dataset_id"))):
                continue
            version, rows = self.fields({**scope, "dataset_id": original})
            names = [field["id"] for field in rows if field["id"] in required]
            if set(names) == required:
                matches.append((version, names))
        if len(matches) != 1:
            raise CatalogStorageError("SOURCE_DATASET_UNRESOLVED")
        return matches[0]
