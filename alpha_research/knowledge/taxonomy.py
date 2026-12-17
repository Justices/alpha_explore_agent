"""Pure deterministic classification; no platform or workflow dependency."""
from collections import defaultdict
from types import MappingProxyType
import re
from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.knowledge.taxonomy_vocabulary import validate_vocabulary, vocabulary_for
from copy import deepcopy


def _exact(text, value):
    return text == value


def _prefix(text, value):
    return text.startswith(value)


def _suffix(text, value):
    return text.endswith(value)


def _token(text, value):
    # Fixed tokenizer; no user/model supplied executable regex.
    return value in re.findall(r"[^\W_]+", text)


# Trusted code registry; the rule document can select a name but cannot
# install a callable. Existing matcher semantics must remain stable.
_MATCHERS = MappingProxyType({"exact": _exact, "prefix": _prefix,
                              "suffix": _suffix, "token": _token})


class Taxonomy:
    """Deterministic, non-executable research classification rule set.

    A source reference/digest binds a rule's declared provenance, but does not
    by itself verify its economic meaning. This class does not publish knowledge.
    """
    ATTRIBUTES = frozenset({"id", "name", "description", "type", "units"})
    MATCHERS = frozenset(_MATCHERS)

    def __init__(self, rules, *, exclusive_axes=(), vocabulary=None):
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
        self._vocabulary = (None if vocabulary is None else
                            deepcopy(validate_vocabulary(vocabulary, checked, self.exclusive_axes)))
        self.version = fingerprint_json(self.specification())

    @property
    def vocabulary(self):
        return deepcopy(self._vocabulary)

    def upgraded(self, previous=()):
        if self._vocabulary is not None:
            return self
        return Taxonomy(**self.specification(),
                        vocabulary=vocabulary_for(self.rules, self.exclusive_axes, previous))

    def specification(self):
        return {"rules": [dict(rule) for rule in self.rules],
                "exclusive_axes": sorted(self.exclusive_axes),
                **({"vocabulary": self.vocabulary} if self._vocabulary is not None else {})}

    @staticmethod
    def _matches(rule, item):
        raw = item.get(rule["attribute"])
        if not isinstance(raw, str):
            return False
        text, value = raw.casefold(), rule["value"].casefold()
        return _MATCHERS[rule["matcher"]](text, value)

    def member_inputs(self, rows):
        """Fingerprints include only attributes actually read by these rules."""
        attributes = sorted({rule["attribute"] for rule in self.rules})
        members = {}
        for item in rows:
            identity = item.get("id") if isinstance(item, dict) else None
            if not isinstance(identity, str) or not identity or identity in members:
                raise ValueError("invalid or duplicate taxonomy member identity")
            members[identity] = fingerprint_json({key: item.get(key) for key in attributes})
        return members

    def assign(self, item):
        matches = [rule for rule in self.rules if self._matches(rule, item)]
        groups = defaultdict(list)
        for rule in matches:
            groups[(rule["axis"], rule["label"])].append(rule["id"])
        return [{"axis": axis, "label": label, "rule_ids": sorted(ids)}
                for (axis, label), ids in sorted(groups.items())]

    def summarize(self, assignments):
        groups, conflicts, unclassified = defaultdict(set), [], []
        for identity, tags in sorted(assignments.items()):
            axes = defaultdict(set)
            if not tags:
                unclassified.append(identity)
            for tag in tags:
                axis, label = tag["axis"], tag["label"]
                axes[axis].add(label)
                groups[(axis, label)].add(identity)
            for axis, labels in sorted(axes.items()):
                if axis in self.exclusive_axes and len(labels) > 1:
                    conflicts.append({"id": identity, "axis": axis, "labels": sorted(labels)})
        return {"rule_version": self.version, "evidence_kind": "SEMANTIC_INFERRED",
                "scanned_count": len(assignments), "classified_count": len(assignments) - len(unclassified),
                "unclassified_ids": unclassified, "conflicts": conflicts,
                "assignments": assignments,
                "groups": [{"axis": axis, "label": label, "count": len(ids),
                            "member_ids": sorted(ids)} for (axis, label), ids in sorted(groups.items())]}

    def classify(self, rows):
        self.member_inputs(rows)
        return self.summarize({item["id"]: self.assign(item) for item in rows})
