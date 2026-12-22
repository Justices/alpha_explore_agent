"""Rule-source resolution and deterministic rule injection responsibilities for KnowledgeService."""
from alpha_research.knowledge.common import KnowledgeError, RULE_MAP, SCOPE_RULE_MAP, _heading_sections


class RuleCatalog:
    def __init__(self, journal):
        self.journal = journal

    def inject_rules(self, task: str):
        if task in {"construct_field_expressions", "plan_dataset_structures",
                    "analyze_dataset_semantics", "analyze_field_semantics", "build_field_relationship_graph",
                    "review_signal_expressions"}:
            task = "construct_batch"
        selectors = RULE_MAP.get(task)
        if selectors is None:
            raise KnowledgeError(f"no deterministic rule mapping for decision task: {task}")
        documents = self.journal.rule_sources()
        canonical, scope, advisory = (documents.get(name) for name in ("canonical", "scope", "advisory"))
        if not canonical or not scope:
            raise KnowledgeError("project rules not provisioned for this account")
        sources = {"canonical": (canonical, "normative"),
                   "scope": (scope, "normative"),
                   "advisory": (advisory, "advisory_only")}
        selectors = [("scope", title) for title in SCOPE_RULE_MAP.get(task, ())] + selectors
        fragments = []
        for source_key, requested_title in selectors:
            source, source_kind = sources[source_key]
            if source is None:
                continue
            matches = [(title, body) for title, body in _heading_sections(source["text"])
                       if title == requested_title.lstrip("# ").strip()]
            if not matches:
                raise KnowledgeError(
                    f"mapped knowledge section missing: {source['name']}#{requested_title}")
            for title, body in matches:
                fragments.append({
                    "source": source["name"], "section": title,
                    "date": source["date"], "validity": "valid",
                    "source_kind": source_kind, "sha256": source["sha256"],
                    "content": body,
                })
        return fragments
