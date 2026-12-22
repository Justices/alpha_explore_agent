"""Field-level projections never authorize an additional simulation."""

from collections import defaultdict

from alpha_research.application.queries.profile_members import ProfileMembers
from alpha_research.domain.catalog import CatalogVersionChanged
from alpha_research.domain.field_diagnostics import diagnostic_progress
from alpha_research.domain.field_filters import FieldFilters, field_catalog_metadata
from alpha_research.domain.field_selection import validate_missing_probes
from alpha_research.knowledge.field_profiles import catalog_profile
from alpha_research.state.fingerprint import fingerprint_json
from workbench.application.database_views import page


class DiagnosticViews:
    def __init__(self, db, partition):
        self.scope = partition["scope"]
        self.dataset = partition["dataset"]["id"]
        self.account = partition["evidence"]["account_namespace"]
        self.partition = partition
        self.members = ProfileMembers(partition, db.knowledge())
        self.observations = defaultdict(list)
        for fact in db.reader.diagnostics(self.scope, self.dataset):
            self.observations[(fact["field_id"], fact["definition_sha"])].append(fact)

    def saved(self, field):
        facts = self.observations.get((field["id"], fingerprint_json(field)))
        if not facts:
            return None
        profile = catalog_profile(field)
        for fact in facts:
            part = profile["diagnostics"].get(fact["dimension"])
            if not part:
                continue
            current = fact["fresh"] and fact["status"] in ("PARTIAL", "OBSERVED", "VERIFIED")
            observation = dict(fact, status=fact["status"] if current else "UNKNOWN")
            if current:
                observation["counts"] = {k: fact[k] for k in ("long_count", "short_count")}
                part["status"] = "PARTIAL"
            part.setdefault("observations", []).append(observation)
        return {"profile": profile, "sha256": fingerprint_json(profile), "observed_at": facts[0]["observed_at"],
                "effective_scope": self.scope, "status": "PARTIAL" if any(f["fresh"] for f in facts) else "UNKNOWN"}

    def item(self, field):
        stored = self.saved(field)
        profile = stored["profile"] if stored else catalog_profile(field)
        progress = diagnostic_progress(self.account, self.scope, self.dataset, field, profile["diagnostics"])
        return dict(id=field["id"], type=field["type"], dataset_id=self.dataset, description=field.get("description"),
                    diagnostic_progress=progress, diagnostics=profile["diagnostics"],
                    publication_lag=profile["publication_lag"], profile_status=stored["status"] if stored else "CATALOG_ONLY",
                    profile_observed_at=stored["observed_at"] if stored else None, profile_scope=self.scope if stored else None,
                    profile_sha256=stored["sha256"] if stored else None, **field_catalog_metadata(field))

    def fields(self, params, filters):
        fields = sorted(self.partition["rows"], key=lambda field: field["id"])
        eligible = [f["id"] for f in fields if f["type"] in ("MATRIX", "VECTOR")
                    and isinstance(f.get("description"), str) and f["description"].strip()]
        indexes = {name: i for i, name in enumerate(eligible)}
        criterion = FieldFilters(q=params.get("q", ""), field_type=params.get("field_type"), filters=filters)
        data = page([r for r in fields if criterion.matches(r)], dict(params, q="", direction="desc"))
        items = [dict(self.item(r), prestudy_eligible=r["id"] in indexes, prestudy_index=indexes.get(r["id"]))
                 for r in data["items"]]
        return dict(data, items=self.members.page(items), prestudy_field_count=len(eligible),
                    filter_metadata_missing=criterion.missing_metadata(fields),
                    catalog_sha256=self.partition["snapshot_sha256"], observed_at=self.partition["observed_at"],
                    taxonomy_status=self.members.taxonomy["taxonomy_status"], status="CACHED")

    def gaps(self, field_id, target, requested):
        field = self.members.index.get(field_id)
        if not field or self.scope["delay"] != 1 or not isinstance(requested, str):
            raise ValueError("补测需要 D1 的指定字段")
        progress = self.item(field)["diagnostic_progress"]
        if not target or progress["target_sha256"] != target:
            raise CatalogVersionChanged("字段或实测记录已变化，请重新查询")
        keys = requested.split(",")
        definition = fingerprint_json(field)
        validate_missing_probes(keys, [(field_id, definition)], len(keys))
        missing = [item for item in progress["missing"] if item["key"] in keys]
        digest = fingerprint_json({"mode": "fill_missing", "target": target, "missing": missing})
        return dict(target_sha256=target, definition_sha256=definition, missing=missing,
                    plan_sha256=digest, operation_id=digest[:32])
