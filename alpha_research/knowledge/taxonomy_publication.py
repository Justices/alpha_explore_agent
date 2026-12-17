"""Independent dataset taxonomy publication; reuse the classification engine."""
from alpha_research.knowledge.taxonomy import Taxonomy
from alpha_research.knowledge.classified_profiles import classified_profiles
from alpha_research.knowledge.intelligence_contracts import (
    RetainedFieldDirectory, RetainedCategoryDirectory, EvidencePublisher, KnowledgeKey, proposal,
)


class TaxonomyPublication:
    def __init__(self, fields: RetainedFieldDirectory, publisher: EvidencePublisher):
        self.fields, self.publisher = fields, publisher

    def publish(self, *, region, delay, universe, dataset_id, rules,
                exclusive_axes=(), producer, expected=None):
        taxonomy = Taxonomy(rules, exclusive_axes=exclusive_axes)
        partition = self.fields.field_partition(region=region, delay=delay, universe=universe,
                                                dataset_id=dataset_id, retain=True)
        evidence = partition["evidence"]
        key = KnowledgeKey.from_evidence(evidence, "dataset_taxonomy", "default")
        if key.scope != {"region": region, "delay": delay, "universe": universe} or key.dataset_id != dataset_id:
            raise ValueError("taxonomy partition identity mismatch")
        return publish_classification(self.publisher, key, evidence, taxonomy, partition["rows"], producer, expected)


def publish_classification(publisher, key, evidence, taxonomy, rows, producer, expected, *, discovery=None):
    record = classification_proposal(key, evidence, taxonomy, rows, producer, discovery=discovery)
    return {**publisher.publish(key, record, expected=expected), "classification": record["body"]["classification"]}


def classification_proposal(key, evidence, taxonomy, rows, producer, *, discovery=None):
    """Materialize the same immutable proposal for immediate or checkpointed publication."""
    # Declared rule provenance is not verified economic truth.
    result = taxonomy.classify(rows)
    body = {"specification": taxonomy.specification(), "classification": result,
            "member_inputs": taxonomy.member_inputs(rows)}
    if discovery is not None:
        body["discovery"] = discovery
    body["classified_profiles"] = classified_profiles(
        key, evidence, taxonomy, result, rows, discovery=discovery)
    return proposal(key, evidence, body, producer)


class CategoryTaxonomyPublication:
    def __init__(self, categories: RetainedCategoryDirectory, publisher: EvidencePublisher):
        self.categories, self.publisher = categories, publisher

    def publish(self, *, region, delay, universe, category_id, rules,
                exclusive_axes=(), producer, expected=None):
        taxonomy = Taxonomy(rules, exclusive_axes=exclusive_axes)
        partition = self.categories.category_partition(region=region, delay=delay, universe=universe,
                                                       category_id=category_id, retain=True)
        evidence = partition["evidence"]
        key = KnowledgeKey.from_evidence(evidence, "category_taxonomy", "default")
        if key.scope != {"region": region, "delay": delay, "universe": universe} or key.category_id != category_id:
            raise ValueError("category partition identity mismatch")
        return publish_classification(self.publisher, key, evidence, taxonomy, partition["rows"], producer, expected)


class ScopeDatasetTaxonomyPublication:
    """Publish one taxonomy over every Dataset in an exact scope archive."""

    def __init__(self, datasets, publisher: EvidencePublisher):
        self.datasets, self.publisher = datasets, publisher

    def publish(self, *, region, delay, universe, rules, exclusive_axes=(), producer, expected=None):
        taxonomy = Taxonomy(rules, exclusive_axes=exclusive_axes)
        scope = {"region": region, "delay": delay, "universe": universe}
        partition = self.datasets.scope_dataset_partition(**scope, retain=True)
        evidence = partition["evidence"]
        key = KnowledgeKey.from_evidence(evidence, "scope_dataset_taxonomy", "default")
        if key.scope != scope or evidence["sha256"] != partition["snapshot_sha256"]:
            raise ValueError("scope Dataset taxonomy evidence mismatch")
        return publish_classification(self.publisher, key, evidence, taxonomy, partition["rows"],
                                      producer, expected)
