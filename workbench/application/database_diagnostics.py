"""Field-level projections never authorize an additional simulation."""

from collections import defaultdict

from alpha_research.application.database_diagnostics import diagnostic_conditions
from alpha_research.application.queries.profile_members import ProfileMembers
from alpha_research.application.task_configuration import initialize_research_config
from alpha_research.domain.catalog_storage import CatalogKey, CatalogStorageError
from alpha_research.errors import ResearchError
from alpha_research.domain.catalog import CatalogVersionChanged
from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.domain.field_diagnostics import diagnostic_progress, target_key
from alpha_research.domain.field_filters import FieldFilters, field_catalog_metadata
from alpha_research.domain.field_selection import prestudy_fields, validate_missing_probes
from alpha_research.knowledge.field_profiles import catalog_profile
from alpha_research.state.fingerprint import fingerprint_json
from workbench.application.database_views import page


def requested_probes(requested, field_id):
    if not isinstance(requested, str):
        raise ValueError("补测需要明确的条件列表")
    keys = requested.split(",")
    return validate_missing_probes(keys, [field_id], len(keys))


class DiagnosticViews:
    def __init__(self, db, partition, *, arguments=()):
        self.db = db
        self.arguments = arguments
        self.scope = partition["scope"]
        self.dataset = partition["dataset"]["id"]
        self.account = partition["evidence"]["account_namespace"]
        self.partition = partition
        self.members = ProfileMembers(partition, db.knowledge())
        self.observations = defaultdict(list)
        self.availability = {}
        self.plans = {}
        self.loaded = False

    def load(self, fields=None):
        # Only the selected page (or one explicitly previewed field) needs a plan.
        # Family coverage requests use the original project observations only.
        query = dict(self.scope)
        if fields is not None:
            query["field_ids"] = [f["id"] for f in fields]
            try:
                (settings_version, settings), (operators_version, operators) = self.db.catalog_documents(
                    CatalogKey("settings"), CatalogKey("operators"))
                plans = diagnostic_conditions(self.account, self.scope, self.dataset, fields,
                    config=initialize_research_config(self.arguments),
                    options=settings, operators=operators["operators"])
                for entry in plans:
                    entry.update(settings_at=settings_version.observed_at.isoformat(),
                                 operators_at=operators_version.observed_at.isoformat())
            except CatalogStorageError as exc:
                if exc.code not in {"CATALOG_NOT_CURRENT", "CATALOG_NOT_FOUND", "DATABASE_ACCESS_DENIED"}:
                    raise
                plans = []
            except (ResearchError, KeyError, ValueError):
                plans = []
            self.plans = {row["key"]: row for row in plans}
            query["conditions"] = plans
        self.observations.clear()
        self.availability.clear()
        for fact in self.db.reader.diagnostics(query, self.dataset):
            if "current_reason" in fact:
                self.availability[fact["key"]] = fact
            else:
                self.observations[(fact["field_id"], fact["definition_sha"])].append(fact)
        self.loaded = True

    def saved(self, field):
        if not self.loaded:
            self.load()
        facts = self.observations.get((field["id"], fingerprint_json(field)))
        if not facts:
            return None
        profile = catalog_profile(field)
        for fact in facts:
            part = profile["diagnostics"].get(fact["dimension"])
            if not part:
                continue
            current = fact["fresh"] and fact["status"] in ("PARTIAL", "OBSERVED", "VERIFIED")
            observation = dict(fact)
            if fact["status"] in ("PARTIAL", "OBSERVED", "VERIFIED"):
                observation["counts"] = {k: fact[k] for k in ("long_count", "short_count")}
            if current:
                part["status"] = "PARTIAL"
            part.setdefault("observations", []).append(observation)
        return {"profile": profile, "sha256": fingerprint_json(profile), "observed_at": facts[0]["observed_at"],
                "effective_scope": self.scope, "status": "PARTIAL" if any(
                    f["fresh"] and f["status"] in ("PARTIAL", "OBSERVED", "VERIFIED") for f in facts) else "UNKNOWN"}

    def item(self, field):
        stored = self.saved(field)
        profile = stored["profile"] if stored else catalog_profile(field)
        progress = diagnostic_progress(self.account, self.scope, self.dataset, field, profile["diagnostics"],
                                       availability=self.availability)
        return dict(id=field["id"], type=field["type"], dataset_id=self.dataset, description=field.get("description"),
                    diagnostic_progress=progress, diagnostics=profile["diagnostics"],
                    publication_lag=profile["publication_lag"], profile_status=stored["status"] if stored else "CATALOG_ONLY",
                    profile_observed_at=stored["observed_at"] if stored else None, profile_scope=self.scope if stored else None,
                    profile_sha256=stored["sha256"] if stored else None, **field_catalog_metadata(field))

    def profile_items(self, items):
        """Join only this page to the same canonical definitions used for local profiles."""
        fields = [self.members.index[row["id"]] for row in items]
        self.load(fields)
        return self.members.page([{**self.item(field), **row} for field, row in zip(fields, items)])

    def fields(self, params, filters):
        fields = sorted(self.partition["rows"], key=lambda field: field["id"])
        indexes = {row["id"]: i for i, row in enumerate(prestudy_fields(fields))}
        criterion = FieldFilters(q=params.get("q", ""), field_type=params.get("field_type"), filters=filters)
        version = fingerprint_json({"catalog": self.partition["snapshot_sha256"], "filters": filters,
                                    "q": params.get("q", ""), "type": params.get("field_type"),
                                    "size": int(params.get("page_size", 20))})
        if params.get("page_version") and params["page_version"] != version:
            raise TaskStorageError("PAGE_CHANGED")
        data = page([r for r in fields if criterion.matches(r)], dict(params, q="", direction="desc"))
        items = [dict(id=r["id"], prestudy_eligible=r["id"] in indexes, prestudy_index=indexes.get(r["id"]))
                 for r in data["items"]]
        return dict(data, items=self.profile_items(items), page_version=version, prestudy_field_count=len(indexes),
                    filter_metadata_missing=criterion.missing_metadata(fields),
                    catalog_sha256=self.partition["snapshot_sha256"], observed_at=self.partition["observed_at"],
                    taxonomy_status=self.members.taxonomy["taxonomy_status"], status="CACHED")

    def gaps(self, field_id, target, requested, *, for_admission=False):
        field = self.members.index.get(field_id)
        if not field or self.scope["delay"] != 1 or not isinstance(requested, str):
            raise ValueError("补测需要 D1 的指定字段")
        self.load([field])
        progress = self.item(field)["diagnostic_progress"]
        if not target or target_key(self.account, self.scope, self.dataset, field) != target:
            raise CatalogVersionChanged("字段或实测记录已变化，请重新查询")
        keys = requested_probes(requested, field_id)
        definition = fingerprint_json(field)
        missing = [item for item in progress["missing"] if item["key"] in keys]
        plans = [self.plans[item["key"]] for item in missing]
        observations = self.observations.get((field_id, definition), [])
        digest = fingerprint_json({"mode": "fill_missing", "target": target, "missing": missing,
                                   "plans": plans, "local_observations": observations})
        result = dict(target_sha256=target, definition_sha256=definition, missing=missing,
                      gap_sha256=digest, conditions=progress["conditions"])
        if for_admission:
            result.update(gap_conditions=plans, gap_observations=observations)
        return result
