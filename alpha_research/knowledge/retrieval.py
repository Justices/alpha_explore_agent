"""Operator, field-note and evidence retrieval responsibilities for KnowledgeService."""
from collections import Counter
import hashlib
import json
import math
import re
from alpha_research.state.store import atomic_write_json
from alpha_research.knowledge.common import KnowledgeError, VALIDITY, CORE_TAGS, _sha256, _document_date, _tokens, _heading_sections


class EvidenceRetriever:
    def __init__(self, *, runs_root, operator_root, field_root, prior_knowledge_path,
                 operator_notes_path, field_notes_path, index_path, validity_path, rules):
        self.runs_root = runs_root
        self.operator_root = operator_root
        self.field_root = field_root
        self.prior_knowledge_path = prior_knowledge_path
        self.operator_notes_path = operator_notes_path
        self.field_notes_path = field_notes_path
        self.index_path = index_path
        self.validity_path = validity_path
        self.rules = rules

    def lookup_operator(self, name: str):
        """Exact operator note lookup; broad question guides are not a match."""
        if not isinstance(name, str) or not name:
            return None
        if self.operator_notes_path.exists():
            try:
                notes = json.loads(self.operator_notes_path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise KnowledgeError("operator_notes.json is unreadable") from exc
            entry = notes.get(name) if isinstance(notes, dict) else None
            if (isinstance(entry, dict) and entry.get("content") and entry.get("source")
                    and entry.get("validity", "valid") == "valid"):
                return {**entry, "name": name, "validity": entry.get("validity", "valid")}
        operator_json = (sorted(self.operator_root.rglob("*.json"))
                         if self.operator_root and self.operator_root.exists() else [])
        for path in operator_json:
            source = self.rules.read_source(path, required=False)
            if source is None:
                continue
            try:
                payload = json.loads(source["text"])
            except ValueError:
                continue
            rows = payload if isinstance(payload, list) else []
            if isinstance(payload, dict):
                for key in ("operators", "results", "result", "data"):
                    if isinstance(payload.get(key), list):
                        rows = payload[key]
                        break
            for index, row in enumerate(rows):
                if isinstance(row, dict) and row.get("name") == name:
                    content = row.get("description") or row.get("definition")
                    if isinstance(content, str) and content.strip():
                        return {"name": name, "content": content,
                                "source": f"{source['path']}#/{index}",
                                "date": source["date"], "validity": "valid",
                                "source_kind": "operator_reference",
                                "sha256": source["sha256"]}
        # Search exact identifier mentions, not prose about a broad operator family.
        operator_markdown = (sorted(self.operator_root.rglob("*.md"))
                             if self.operator_root and self.operator_root.exists() else [])
        for path in operator_markdown:
            source = self.rules.read_source(path, required=False)
            if source is None:
                continue
            sections = _heading_sections(source["text"])
            for title, body in sections:
                if title.casefold() == name.casefold():
                    return {"name": name, "content": body,
                            "source": f"{source['path']}#{title}",
                            "date": source["date"], "validity": "valid",
                            "source_kind": "operator_reference",
                            "sha256": source["sha256"]}
        return None


    def lookup_field_note(self, field_id: str):
        if not isinstance(field_id, str) or not field_id:
            return None
        if self.field_notes_path.exists():
            try:
                notes = json.loads(self.field_notes_path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise KnowledgeError("field_notes.json is unreadable") from exc
            note = notes.get(field_id) if isinstance(notes, dict) else None
            if (isinstance(note, dict) and note.get("content") and note.get("source")
                    and note.get("validity", "valid") == "valid"):
                return {**note, "field_id": field_id,
                        "validity": note.get("validity", "valid")}
        # Snapshots contribute identifiers and types only. Their platform facts
        # are deliberately excluded from model evidence and never override live API.
        field_snapshots = (sorted(self.field_root.rglob("*.json"))
                           if self.field_root and self.field_root.exists() else [])
        for path in field_snapshots:
            try:
                payload = json.loads(path.read_text(encoding="utf-8-sig"))
            except (OSError, ValueError):
                continue
            rows = payload if isinstance(payload, list) else payload.get("results", []) if isinstance(payload, dict) else []
            if isinstance(rows, dict):
                rows = [rows]
            for row in rows if isinstance(rows, list) else []:
                if isinstance(row, dict) and row.get("id") == field_id:
                    dataset = row.get("dataset") or {}
                    return {"field_id": field_id, "type": row.get("type"),
                            "dataset_id": dataset.get("id") if isinstance(dataset, dict) else dataset,
                            "source": str(path.resolve()), "date": _document_date("", path),
                            "validity": "pending", "reference_only": True,
                            "content": "Exact field identifier and type reference only; confirm facts with live scoped API."}
        return None


    def _prior_knowledge_documents(self, overrides):
        source = self.rules.read_source(self.prior_knowledge_path, required=False)
        if source is None:
            return []
        known_datasets = ({path.stem for path in self.field_root.rglob("*.json")
                           if path.is_file() and not path.stem.startswith("_")}
                          if self.field_root and self.field_root.exists() else set())
        lines = source["text"].splitlines()
        headings = []
        for index, line in enumerate(lines):
            match = re.match(r"^(#{1,6})\s+(.+?)\s*#*\s*$", line)
            if match:
                headings.append((index, len(match.group(1)), match.group(2).strip()))
        if not headings:
            headings = [(0, 1, "document")]
        docs = []
        for offset, (start, level, title) in enumerate(headings):
            end = len(lines)
            child = False
            for next_start, next_level, _ in headings[offset + 1:]:
                if next_level <= level:
                    end = next_start
                    break
                child = True
            if child:
                continue
            content = "\n".join(lines[start:end]).strip()
            if not content:
                continue
            code_terms = re.findall(r"`([^`]+)`", content)
            datasets = sorted(set(code_terms).intersection(known_datasets)) or ["*"]
            signatures = sorted(set(re.findall(r"\b(?:S_[A-Z0-9_]+|C_[A-Z0-9_]+)\b", content)))
            if not signatures:
                signature_map = {"LOW_SHARPE": "S_SHARPE", "LOW_FITNESS": "S_FITNESS",
                                 "LOW_2Y_SHARPE": "S_2Y", "HIGH_TURNOVER": "S_TURNOVER_HI",
                                 "LOW_TURNOVER": "S_TURNOVER_LO"}
                signatures = sorted({value for key, value in signature_map.items()
                                     if key in content}) or ["none"]
            slug = re.sub(r"[^a-z0-9]+", "_", title.casefold()).strip("_")[:48]
            if not slug:
                slug = hashlib.sha256(title.encode("utf-8")).hexdigest()[:12]
            tags = {"dataset_id": datasets,
                    "mechanism": [f"prior:{slug}"],
                    "failure_signature": signatures,
                    "field_generation": ["unclassified"]}
            pointer = f"#/sections/{start + 1}/{title}"
            source_ref = f"{source['path']}{pointer}"
            digest = _sha256((content + source_ref).encode("utf-8"))
            evidence_id = digest[:20]
            override = overrides.get(evidence_id) or overrides.get(source_ref) or {}
            validity = override.get("validity", "valid")
            if validity not in VALIDITY:
                raise KnowledgeError(f"invalid prior validity for {source_ref}")
            docs.append({"id": evidence_id, "content": content, "source": source_ref,
                         "date": source["date"], "validity": validity,
                         "validity_reason": override.get("reason"),
                         "source_kind": "prior_advisory", "tags": tags,
                         "scope": {"region": None, "delay": None, "universe": None},
                         "batch": None})
        return docs


    def index_documents(self):
        overrides = {}
        if self.validity_path.exists():
            try:
                overrides = json.loads(self.validity_path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise KnowledgeError("evidence_validity.json is unreadable") from exc
            if not isinstance(overrides, dict):
                raise KnowledgeError("evidence_validity.json schema is unsupported")
        docs = self._prior_knowledge_documents(overrides)
        indexed_batches = set()
        for prereg_path in sorted(self.runs_root.rglob("prereg.json")) if self.runs_root.exists() else []:
            batch_dir = prereg_path.parent
            indexed_batches.add(str(batch_dir.resolve()))
            results_path = batch_dir / "results.json"
            void_path = batch_dir / "void.json"
            if not results_path.exists() and not void_path.exists():
                continue
            intent_path = batch_dir / "simulation_intent.json"
            if results_path.exists():
                try:
                    if json.loads(intent_path.read_text(encoding="utf-8")).get("status") != "READ_BACK":
                        continue
                except (OSError, ValueError):
                    continue
            diagnosis_path = batch_dir / "diagnosis.json"
            context_path = batch_dir / "batch_context.json"
            try:
                prereg = json.loads(prereg_path.read_text(encoding="utf-8"))
                results = (json.loads(results_path.read_text(encoding="utf-8"))
                           if results_path.exists() else {})
                diagnosis = json.loads(diagnosis_path.read_text(encoding="utf-8")) if diagnosis_path.exists() else {}
                context = json.loads(context_path.read_text(encoding="utf-8")) if context_path.exists() else {}
                void_record = (json.loads(void_path.read_text(encoding="utf-8"))
                               if void_path.exists() else {})
            except (OSError, ValueError):
                continue
            proposal = prereg.get("proposal") or {}
            expression_by_id = {}
            variants = prereg.get("variants") or []
            for alpha_id, row in (results.get("readback") or {}).items():
                details = row.get("details") or {}
                code = (((details.get("regular") or {}).get("code")
                         if isinstance(details.get("regular"), dict) else None))
                expression_by_id[alpha_id] = code
            all_expressions = [v.get("expression") for v in variants if isinstance(v, dict)]
            gate = results.get("gate") or {}
            dia_by_alpha = diagnosis.get("alphas") or {}
            source_date = results_path if results_path.exists() else void_path
            date = (context.get("started_at") or "")[:10] or _document_date("", source_date)
            rows = list(gate.items())
            if not rows and void_record:
                rows = [("void", {"status": "VOID", "failures": [], "pending": []})]
            for i, (alpha_id, verdict) in enumerate(rows):
                dia = dia_by_alpha.get(alpha_id) or {}
                signatures = dia.get("signatures") or []
                mechanism = proposal.get("mechanism_tags") or ["unclassified"]
                generation = proposal.get("field_generation_tags") or sorted({
                    row.get("field_id") for row in proposal.get("field_report", [])
                    if isinstance(row, dict) and row.get("field_id")})
                tags = {
                    "dataset_id": prereg.get("dataset_id", "unknown"),
                    "mechanism": mechanism,
                    "failure_signature": signatures or ["none"],
                    "field_generation": generation or ["unclassified"],
                }
                readback = (results.get("readback") or {}).get(alpha_id) or {}
                metric = (readback.get("details") or {}).get("is") or {}
                attribution = results.get("attribution", "")
                if not isinstance(attribution, str):
                    attribution = json.dumps(attribution, ensure_ascii=False, sort_keys=True)
                content = "\n".join(str(part) for part in (
                    proposal.get("hypothesis", ""), proposal.get("expected_sign", ""),
                    all_expressions[i] if i < len(all_expressions) else expression_by_id.get(alpha_id, ""),
                    attribution, json.dumps(metric, ensure_ascii=False),
                    json.dumps(verdict, ensure_ascii=False),
                    json.dumps(dia, ensure_ascii=False), json.dumps(void_record, ensure_ascii=False),
                ) if part)
                pointer = f"#/gate/{alpha_id}" if gate else "#/void"
                source = f"{source_date.resolve()}{pointer}"
                digest = _sha256((content + source).encode("utf-8"))
                evidence_id = digest[:20]
                validity = "void" if void_record else "valid"
                override = overrides.get(evidence_id) or overrides.get(source) or {}
                if override:
                    validity = override.get("validity", validity)
                if validity not in VALIDITY:
                    raise KnowledgeError(f"invalid validity for evidence {evidence_id}")
                docs.append({"id": evidence_id, "content": content, "source": source,
                             "date": date, "validity": validity,
                             "validity_reason": (override.get("reason") if override else
                                                 void_record.get("reason") if void_record else None),
                             "source_kind": "batch_evidence", "tags": tags,
                             "scope": {key: (prereg.get("scope") or {}).get(key)
                                       for key in ("region", "delay", "universe")},
                             "batch": str(batch_dir.resolve())})
            probe_path = batch_dir / "probe_evidence.json"
            if results_path.exists() and probe_path.exists():
                try:
                    probe_payload = json.loads(probe_path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    probe_payload = {}
                for index, observation in enumerate(probe_payload.get("observations", [])):
                    if not isinstance(observation, dict):
                        continue
                    content = json.dumps(observation, ensure_ascii=False, sort_keys=True)
                    source = f"{probe_path.resolve()}#/observations/{index}"
                    evidence_id = _sha256((content + source).encode("utf-8"))[:20]
                    override = overrides.get(evidence_id) or overrides.get(source) or {}
                    validity = override.get("validity", "valid")
                    if validity not in VALIDITY:
                        raise KnowledgeError(f"invalid validity for probe evidence {evidence_id}")
                    field_id = observation.get("field_id")
                    field_type = observation.get("field_type") or "unknown"
                    docs.append({"id": evidence_id, "content": content, "source": source,
                                 "date": date, "validity": validity,
                                 "validity_reason": override.get("reason"),
                                 "source_kind": "probe_evidence",
                                 "tags": {"dataset_id": prereg.get("dataset_id", "unknown"),
                                          "mechanism": ["field_probe"],
                                          "failure_signature": ["none"],
                                          "field_generation": [f"{field_id}:{field_type}"]},
                                 "scope": {key: (prereg.get("scope") or {}).get(key)
                                           for key in ("region", "delay", "universe")},
                                 "batch": str(batch_dir.resolve())})
        for void_path in sorted(self.runs_root.rglob("void.json")) if self.runs_root.exists() else []:
            batch_dir = void_path.parent
            if str(batch_dir.resolve()) in indexed_batches:
                continue
            context_path = batch_dir / "batch_context.json"
            try:
                void_record = json.loads(void_path.read_text(encoding="utf-8"))
                context = json.loads(context_path.read_text(encoding="utf-8")) if context_path.exists() else {}
            except (OSError, ValueError):
                continue
            source = f"{void_path.resolve()}#/void"
            content = json.dumps({"context": context, "void": void_record},
                                 ensure_ascii=False, sort_keys=True)
            digest = _sha256((content + source).encode("utf-8"))
            evidence_id = digest[:20]
            override = overrides.get(evidence_id) or overrides.get(source) or {}
            validity = override.get("validity", "void")
            if validity not in VALIDITY:
                raise KnowledgeError(f"invalid void evidence validity for {source}")
            scope = context.get("scope") or {}
            docs.append({"id": evidence_id, "content": content, "source": source,
                         "date": (context.get("started_at") or "")[:10] or
                                 _document_date("", void_path),
                         "validity": validity,
                         "validity_reason": override.get("reason") or void_record.get("reason"),
                         "source_kind": "void_batch",
                         "tags": {"dataset_id": context.get("dataset_id", "unknown"),
                                  "mechanism": ["unclassified"],
                                  "failure_signature": ["none"],
                                  "field_generation": ["unclassified"]},
                         "scope": {key: scope.get(key) for key in
                                   ("region", "delay", "universe")},
                         "batch": str(batch_dir.resolve())})
        docs.sort(key=lambda item: (item["date"], item["source"], item["id"]))
        index = {"schema_version": 1, "method": "heading-tags-bm25",
                 "documents": docs}
        atomic_write_json(self.index_path, index)
        return docs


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
        corpus_tokens = [Counter(_tokens(doc["content"])) for doc in eligible]
        n_docs = len(eligible)
        avg_len = (sum(sum(counter.values()) for counter in corpus_tokens) / n_docs
                   if n_docs else 0.0)
        df = Counter(term for counter in corpus_tokens for term in counter)
        query_terms = _tokens(query_text)
        for key in ("mechanism", "failure_signature", "field_generation"):
            values = query_tags.get(key) or []
            if isinstance(values, str):
                values = [values]
            query_terms.extend(term for value in values for term in _tokens(value))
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
