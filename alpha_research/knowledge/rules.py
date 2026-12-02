"""Rule-source resolution and deterministic rule injection responsibilities for KnowledgeService."""
from pathlib import Path
from alpha_research.state.paths import expand_path
from alpha_research.knowledge.common import KnowledgeError, RULE_MAP, SCOPE_RULE_MAP, _sha256, _document_date, _heading_sections


class KnowledgeRulesMixin:
    def _resolve_path(self, value):
        path = expand_path(value)
        if not path.is_absolute():
            path = self.state_root / path
        return path.resolve()
    
    def _knowledge_path(self, key, *root_parts):
        configured = self.cfg.get(key)
        if configured:
            return self._resolve_path(configured)
        return None
    
    def _read_source(self, path: Path | None, *, required: bool):
        if path is None:
            if required:
                raise KnowledgeError(
                    "this project's AGENTS.md is unavailable; restore it in the project root")
            return None
        try:
            raw = path.read_bytes()
        except OSError as exc:
            if required:
                raise KnowledgeError(f"required knowledge source unavailable: {path}") from exc
            return None
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            if required:
                raise KnowledgeError(f"knowledge source is not UTF-8: {path}") from exc
            return None
        return {"text": text, "sha256": _sha256(raw),
                "date": _document_date(text, path), "path": str(path.resolve())}
    
    def inject_rules(self, task: str):
        if task == "construct_field_expressions":
            task = "construct_batch"
        selectors = RULE_MAP.get(task)
        if selectors is None:
            raise KnowledgeError(f"no deterministic rule mapping for decision task: {task}")
        canonical = self._read_source(self.canonical_path, required=True)
        scope = self._read_source(self.scope_path, required=True)
        advisory = self._read_source(self.advisory_path, required=False)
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
                    f"mapped knowledge section missing: {source['path']}#{requested_title}")
            for title, body in matches:
                fragments.append({
                    "source": source["path"], "section": title,
                    "date": source["date"], "validity": "valid",
                    "source_kind": source_kind, "sha256": source["sha256"],
                    "content": body,
                })
        return fragments
