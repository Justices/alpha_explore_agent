"""Data cognition independent of Research Agent orchestration.

These initial projections use verified platform directory data only.
Research classifications are explicitly supplied, versioned rule sets;
they never change the platform's Category or Field type.
"""
from collections import Counter, defaultdict
from types import MappingProxyType
import re

from alpha_research.state.fingerprint import fingerprint_json


class Taxonomy:
    """Deterministic, non-executable research classification rule set.

    A source reference/digest binds a rule's declared provenance, but does not
    by itself verify its economic meaning. This class does not publish knowledge.
    """
    ATTRIBUTES = frozenset({"id", "name", "description", "type", "units"})
    MATCHERS = frozenset({"exact", "token", "prefix", "suffix"})

    def __init__(self, rules, *, exclusive_axes=()):
        if not isinstance(rules, list) or len(rules) > 256:
            raise ValueError("taxonomy requires at most 256 rules")
        if not isinstance(exclusive_axes, (list, tuple)) or any(
                not isinstance(axis, str) or not axis or len(axis) > 120
                for axis in exclusive_axes):
            raise ValueError("invalid exclusive taxonomy axes")
        expected = {"id", "axis", "label", "attribute", "matcher", "value",
                    "source_ref", "source_sha256"}
        checked = []
        for row in rules:
            if not isinstance(row, dict) or set(row) != expected:
                raise ValueError("invalid taxonomy rule shape")
            if any(not isinstance(v, str) or not v.strip() or len(v) > 512
                   for v in row.values()):
                raise ValueError("invalid taxonomy rule value")
            if (row["attribute"] not in self.ATTRIBUTES or row["matcher"] not in self.MATCHERS
                    or re.fullmatch(r"[0-9a-f]{64}", row["source_sha256"]) is None):
                raise ValueError("unsupported taxonomy rule or provenance")
            checked.append(dict(row))
        if len({row["id"] for row in checked}) != len(checked):
            raise ValueError("duplicate taxonomy rule id")
        checked.sort(key=lambda row: row["id"])
        self.rules = tuple(MappingProxyType(row) for row in checked)
        self.exclusive_axes = frozenset(exclusive_axes)
        self.version = fingerprint_json({"rules": checked,
                                         "exclusive_axes": sorted(self.exclusive_axes)})

    @staticmethod
    def _matches(rule, item):
        raw = item.get(rule["attribute"])
        if not isinstance(raw, str):
            return False
        text, value = raw.casefold(), rule["value"].casefold()
        matcher = rule["matcher"]
        if matcher == "exact":
            return text == value
        if matcher == "prefix":
            return text.startswith(value)
        if matcher == "suffix":
            return text.endswith(value)
        # The tokenizer is fixed code, not a user-supplied regular expression.
        return value in re.findall(r"[^\W_]+", text)

    def classify(self, rows):
        identities = set()
        groups = defaultdict(set)
        assignments, conflicts, unclassified = {}, [], []
        for item in rows:
            identity = item.get("id") if isinstance(item, dict) else None
            if not isinstance(identity, str) or not identity or identity in identities:
                raise ValueError("invalid or duplicate taxonomy member identity")
            identities.add(identity)
            matches = [rule for rule in self.rules if self._matches(rule, item)]
            axes = defaultdict(set)
            for rule in matches:
                axes[rule["axis"]].add(rule["label"])
                groups[(rule["axis"], rule["label"])].add(identity)
            if not matches:
                unclassified.append(identity)
            assignments[identity] = [{"axis": axis, "label": label,
                                      "rule_ids": sorted(rule["id"] for rule in matches
                                                         if rule["axis"] == axis and rule["label"] == label)}
                                     for axis, labels in sorted(axes.items()) for label in sorted(labels)]
            for axis, labels in axes.items():
                if axis in self.exclusive_axes and len(labels) > 1:
                    conflicts.append({"id": identity, "axis": axis, "labels": sorted(labels)})
        return {"rule_version": self.version, "evidence_kind": "SEMANTIC_INFERRED",
                "scanned_count": len(identities), "classified_count": len(identities) - len(unclassified),
                "unclassified_ids": sorted(unclassified), "conflicts": conflicts,
                "assignments": assignments,
                "groups": [{"axis": axis, "label": label, "count": len(ids),
                            "member_ids": sorted(ids)} for (axis, label), ids in sorted(groups.items())]}


class DataIntelligence:
    """Independent read-only structural profiling use cases.

    The injected catalog is the only authority for available scope and members.
    No model call, simulation or research workflow is required.
    """
    def __init__(self, catalog):
        self.catalog = catalog

    def categories(self, *, region, delay, universe, category=None, refresh=False, taxonomy=None):
        result = self.catalog.datasets(region, delay, universe, refresh=refresh)
        labels = {row["id"]: row["name"] for row in result["categories"]}
        groups = defaultdict(list)
        for row in result["datasets"]:
            for key in sorted(set(row["categories"])):
                groups[key].append(row)
        items = []
        for key in sorted(labels):
            if category is not None and category != key:
                continue
            datasets = groups[key]
            known = [row.get("field_count") for row in datasets
                     if type(row.get("field_count")) is int and row["field_count"] >= 0]
            items.append({"id": key, "name": labels[key], "dataset_count": len(datasets),
                          "reported_field_count_sum": sum(known) if len(known) == len(datasets) else None,
                          "field_count_reported_datasets": len(known),
                          "datasets": [{"id": row["id"], "name": row["name"],
                                        "field_count": row.get("field_count")} for row in datasets],
                          "evidence_kind": "PLATFORM",
                          "taxonomy_status": "PROPOSED" if taxonomy is not None else "NOT_FOUND",
                          "research_classification": taxonomy.classify(datasets) if taxonomy is not None else None})
        if category is not None and category not in labels and result["complete"]:
            raise ValueError("Category 不属于当前平台数据目录")
        return {"kind": "categories", "source": result["source"],
                "scope": {"region": region, "delay": delay, "universe": universe},
                "observed_at": result["observed_at"], "cache_status": result["cache_status"],
                "complete": result["complete"], "items": items,
                "category_count": len(labels), "unique_dataset_count": len(result["datasets"]),
                "uncategorized_count": result["uncategorized_count"],
                "taxonomy_status": "PROPOSED" if taxonomy is not None else "NOT_FOUND",
                "categories": result["categories"], "datasets": result["datasets"]}

    def dataset(self, *, region, delay, universe, dataset_id, refresh=False, taxonomy=None):
        evidence = self.catalog.field_partition(region=region, delay=delay, universe=universe,
                                                dataset_id=dataset_id, refresh=refresh)
        rows = evidence["rows"]
        counts = Counter(row.get("type") if isinstance(row.get("type"), str) and row["type"]
                         else "UNKNOWN" for row in rows)
        result = {"kind": "dataset", "source": "BRAIN", "scope": evidence["scope"],
                  "dataset": evidence["dataset"], "datasets": evidence["datasets"],
                  "categories": evidence["categories"], "observed_at": evidence["observed_at"],
                  "cache_status": evidence["cache_status"], "snapshot_sha256": evidence["snapshot_sha256"],
                  "complete": True, "scanned_field_count": len(rows),
                  "storage_type_groups": [{"type": key, "count": count, "evidence_kind": "PLATFORM"}
                                          for key, count in sorted(counts.items())],
                  "taxonomy_status": "NOT_FOUND", "research_classification": None}
        if taxonomy is not None:
            result["research_classification"] = taxonomy.classify(rows)
            result["taxonomy_status"] = "PROPOSED"
        return result
