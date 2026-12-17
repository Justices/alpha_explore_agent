"""Workbench launch validation over the shared platform foundation."""

from alpha_research.integrations.brain.platform_catalog import (
    PlatformCatalog as SharedPlatformCatalog, CATALOG_TTL, _digest,
)


from alpha_research.application.queries.pagination import page_rows, validate_page, validate_search, matches_query


def dataset_page(result, *, page=1, page_size=20, q="", direction="asc"):
    """Page a verified directory, keeping compact membership options separate."""
    validate_page(page, page_size)
    needle = validate_search(q, direction)
    rows = result["datasets"]
    filtered = [row for row in rows if matches_query(row, needle, ("id", "name", "categories"))]
    filtered.sort(key=lambda row: row["id"], reverse=direction == "desc")
    # Complete is the original platform completeness, not page completeness.
    # The full row directory stays in the shared catalog; only compact IDs/names
    # travel for selectors which must still validate all eligible members.
    options = [{"id": row["id"], "name": row.get("name")} for row in rows]
    return {**{key: value for key, value in result.items() if key != "datasets"},
            **page_rows(filtered, page=page, page_size=page_size), "datasets": options,
            "count_is_partial": result["complete"] is not True}


class PlatformCatalog:
    """Explicit composition adapter; workflow admission is not a catalog subtype."""

    def __init__(self, service, *, catalog=None):
        self.catalog = catalog if catalog is not None else SharedPlatformCatalog(service)
        self.root = self.catalog.root

    def settings(self, refresh=False):
        return self.catalog.settings(refresh)

    def datasets(self, region, delay=1, universe=None, category=None, refresh=False):
        return self.catalog.datasets(region, delay, universe, category, refresh)

    def dataset_page(self, region, delay=1, universe=None, category=None, refresh=False,
                     *, page=1, page_size=20, q="", direction="asc"):
        validate_page(page, page_size)
        validate_search(q, direction)
        return dataset_page(self.datasets(region, delay, universe, category, refresh),
                            page=page, page_size=page_size, q=q, direction=direction)

    def fields(self, **params):
        return self.catalog.fields(**params)

    def field_partition(self, **params):
        return self.catalog.field_partition(**params)

    def historical_field_partition(self, run_root, *, region, delay, universe, dataset_id):
        """Delegate historical evidence lookup without refreshing or admitting work."""
        return self.catalog.historical_field_partition(
            run_root, region=region, delay=delay, universe=universe, dataset_id=dataset_id,
        )

    def category_partition(self, **params):
        return self.catalog.category_partition(**params)

    def scope_dataset_partition(self, *, region, delay, universe, pinned):
        """Only read a scope version already selected by the catalog query."""
        if not pinned:
            raise ValueError("缺少 Dataset 目录版本")
        return self.catalog.scope_dataset_partition(
            region=region, delay=delay, universe=universe, pinned=pinned)

    def feedback_identity(self):
        return self.catalog.feedback_identity()

    def profile_identity(self):
        return self.catalog.profile_identity()

    def read_verified_catalog(self, evidence):
        return self.catalog.read_verified_catalog(evidence)

    def verify_catalog_evidence(self, evidence):
        return self.catalog.verify_catalog_evidence(evidence)

    def pull_fields(self, region, delay, universe, dataset_ids):
        return self.catalog.pull_fields(region, delay, universe, dataset_ids)

    def pull_operators(self):
        return self.catalog.pull_operators()

    def validate_request(self, workflow, request):
        region = request.get("region")
        if region is None and workflow == "optimization":
            return
        delay = request.get("delay", 1) if workflow == "regular" else request.get("delay")
        allowed = [row for row in self.settings()["scopes"] if row["region"] == region
                   and (delay is None or row["delay"] == delay)]
        if not allowed:
            raise ValueError("Region / Delay 不属于平台有效范围")
        if workflow != "regular":
            return
        if type(delay) is not int or delay != 1:
            raise ValueError("Regular research supports Delay 1 only")
        universe = request.get("universe")
        if universe is not None and not any(universe in row["universes"] for row in allowed):
            raise ValueError("Universe 不属于所选 Region / Delay")
        category, selected = request.get("category"), request.get("dataset_ids", [])
        result = self.datasets(region, delay, universe, category)
        if not result["complete"]:
            raise ValueError("数据集目录自动准备未完成：" + ", ".join(result["missing_universes"]))
        ids = {row["id"] for row in result["datasets"]}
        if not ids or any(value not in ids for value in selected):
            raise ValueError("当前平台范围无可用数据集，或所选 Dataset / Category 已失效")
        # Field/operator evidence is prepared for each effective scope by the
        # admitted agent. Launch never downloads all research dependencies.
