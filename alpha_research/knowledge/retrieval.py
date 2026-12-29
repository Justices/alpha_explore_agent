"""Operator, field-note and evidence retrieval responsibilities for KnowledgeService."""
from collections import Counter
import math
from alpha_research.knowledge.common import KnowledgeError, CORE_TAGS, knowledge_digest, knowledge_tokens


class EvidenceRetriever:
    def __init__(self, journal):
        self.journal = journal

    def _lookup(self, kind, key):
        if not isinstance(key, str) or not key:
            return None
        row = self.journal.lookup_note(kind + "_note", key)
        if row:
            return {**row, "name" if kind == "operator" else "field_id": key,
                    "source_kind": kind + "_note", "sha256": knowledge_digest(row["content"].encode("utf-8"))}
        return None

    def lookup_operator(self, name):
        return self._lookup("operator", name)

    def lookup_field_note(self, field_id):
        return self._lookup("field", field_id)

    def index_documents(self):
        return self.journal.index_documents()

    def search_evidence(self, query_tags: dict, k: int = 5,
                        query_text: str = "", include_history: bool = False,
                        _documents=None):
        if not isinstance(query_tags, dict) or any(key not in query_tags for key in CORE_TAGS):
            raise KnowledgeError(f"L3 query requires structured tags: {', '.join(CORE_TAGS)}")
        if not isinstance(k, int) or k < 1:
            raise KnowledgeError("evidence result count must be positive")
        docs = self.index_documents() if _documents is None else _documents
        eligible = []
        for doc in docs:
            if doc["validity"] != "valid" and not include_history:
                continue
            wanted_scope = query_tags.get("scope") or {}
            if any(value is not None and doc["scope"].get(key) not in {None, value}
                   for key, value in wanted_scope.items()):
                continue
            dataset = query_tags.get("dataset_id")
            if dataset and dataset != "*":
                observed_dataset = doc["tags"]["dataset_id"]
                observed_datasets = ([observed_dataset] if isinstance(observed_dataset, str)
                                     else observed_dataset)
                if dataset not in observed_datasets and "*" not in observed_datasets:
                    continue
            eligible.append(doc)
        corpus_tokens = [Counter(knowledge_tokens(doc["content"])) for doc in eligible]
        n_docs = len(eligible)
        avg_len = (sum(sum(counter.values()) for counter in corpus_tokens) / n_docs
                   if n_docs else 0.0)
        df = Counter(term for counter in corpus_tokens for term in counter)
        query_terms = knowledge_tokens(query_text)
        for key in ("mechanism", "failure_signature", "field_generation"):
            values = query_tags.get(key) or []
            if isinstance(values, str):
                values = [values]
            query_terms.extend(term for value in values for term in knowledge_tokens(value))
        q = Counter(query_terms)
        scored = []
        for doc, tf in zip(eligible, corpus_tokens):
            length = sum(tf.values())
            score = 0.0
            for term, qf in q.items():
                frequency = tf.get(term, 0)
                if not frequency:
                    continue
                idf = math.log(1 + (n_docs - df[term] + 0.5) / (df[term] + 0.5))
                denom = frequency + 1.5 * (1 - 0.75 + 0.75 * length / (avg_len or 1))
                score += idf * frequency * 2.5 / denom * qf
            for tag_key in ("mechanism", "failure_signature", "field_generation"):
                values = query_tags.get(tag_key) or []
                if isinstance(values, str):
                    values = [values]
                observed = doc["tags"].get(tag_key) or []
                if isinstance(observed, str):
                    observed = [observed]
                score += 2.0 * len(set(values).intersection(observed))
            scored.append((score, doc["source"], doc))
        scored.sort(key=lambda row: (-row[0], row[1], row[2]["id"]))
        valid = [{**doc, "score": round(score, 8)} for score, _, doc in scored
                 if score > 0 and doc["validity"] == "valid"]
        old = [{**doc, "score": round(score, 8), "history_only": True}
               for score, _, doc in scored
               if score > 0 and doc["validity"] != "valid"]
        return old[:k] if include_history else valid[:k]
