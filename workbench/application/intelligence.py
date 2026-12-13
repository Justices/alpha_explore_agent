"""Composition and request boundary for independent cognition.

No task admission or Research Agent orchestration is invoked by these
manual publication and query use cases.
"""
from alpha_research.data_intelligence import DataIntelligence
from alpha_research.knowledge.classification_graph import ClassificationGraph
from alpha_research.knowledge.intelligence_contracts import KnowledgeKey
from alpha_research.knowledge.intelligence_repository import IntelligenceRepository
from alpha_research.knowledge.taxonomy_publication import TaxonomyPublication, CategoryTaxonomyPublication
from alpha_research.research_intelligence import ResearchIntelligence
from alpha_research.state.project_layout import ProjectLayout


class WorkbenchIntelligence:
    def __init__(self, catalog, state_root):
        self.catalog = catalog
        self.repository = IntelligenceRepository(ProjectLayout.discover().catalog_root(state_root))
        self.data = DataIntelligence(catalog, catalog, self.repository, catalog)
        self.category_taxonomy = CategoryTaxonomyPublication(catalog, self.repository)
        self.taxonomy = TaxonomyPublication(catalog, self.repository)
        self.research = ResearchIntelligence(catalog, self.repository)
        self.graph = ClassificationGraph(catalog, catalog, self.repository)

    def publish(self, path, request):
        common = {"region", "delay", "universe", "dataset_id", "producer", "expected"}
        if path == "/api/data-intelligence/taxonomy":
            if set(request) != common | {"rules", "exclusive_axes"}:
                raise ValueError("分类发布参数无效")
            result = self.taxonomy.publish(**request)
        elif path == "/api/data-intelligence/category-taxonomy":
            if set(request) != (common - {"dataset_id"}) | {"category_id", "rules", "exclusive_axes"}:
                raise ValueError("类别分类发布参数无效")
            result = self.category_taxonomy.publish(**request)
        elif path == "/api/research-intelligence/directions":
            if set(request) != common | {"direction_id", "direction"}:
                raise ValueError("研究方向发布参数无效")
            result = self.research.publish_direction(**request)
        else:
            raise ValueError("认知操作无效")
        return (409 if result["status"] == "CONFLICT" else 200), result

    def direction(self, *, region, delay, universe, dataset_id, direction_id):
        partition = self.catalog.field_partition(region=region, delay=delay, universe=universe,
                                                  dataset_id=dataset_id)
        key = KnowledgeKey.from_evidence(partition["evidence"], "research_direction", direction_id)
        result = self.repository.latest(key)
        if result["status"] == "AVAILABLE":
            if result["record"]["evidence"]["sha256"] != partition["snapshot_sha256"]:
                return {**result, "status": "STALE"}
        return result
