"""Independent dataset taxonomy publication; reuse the classification engine."""
from alpha_research.knowledge.taxonomy import Taxonomy
from alpha_research.knowledge.intelligence_contracts import (
    RetainedFieldDirectory, EvidencePublisher, KnowledgeKey, proposal,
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
        # Source references on proposed rules are declared provenance, not
        # validated semantic truth; publish only inferred classification.
        result = taxonomy.classify(partition["rows"])
        body = {"specification": taxonomy.specification(), "classification": result}
        record = proposal(key, evidence, body, producer)
        return {**self.publisher.publish(key, record, expected=expected), "classification": result}
