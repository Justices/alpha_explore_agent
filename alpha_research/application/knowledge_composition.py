"""Knowledge maintenance uses the scoped review role and never starts a provider."""

import json

from alpha_research.application.task_composition import open_knowledge_journal
from alpha_research.knowledge.administration import KnowledgeAdministration
from alpha_research.knowledge.notes import NoteRepository
from alpha_research.knowledge.remedies import RemedyRepository
from alpha_research.knowledge.retrieval import EvidenceRetriever
from alpha_research.knowledge.validity import EvidenceValidityService


def manage_knowledge(args):
    with open_knowledge_journal() as journal:
        evidence = EvidenceRetriever(journal)
        service = KnowledgeAdministration(
            notes=NoteRepository(journal), remedies=RemedyRepository(journal), evidence=evidence,
            journal=journal, validity=EvidenceValidityService(evidence=evidence, journal=journal))
        if args.command == "evidence-validity":
            return service.validity.set_evidence_validity(args.evidence_id, args.status, args.reason, args.operator)
        if args.knowledge_command == "list":
            result = service.list_managed(args.kind)
        elif args.knowledge_command == "show":
            result = service.get_managed(args.kind, args.id)
        elif args.knowledge_command == "note":
            content = args.content
            result = service.notes.put_note(
                args.kind, args.key, content, args.source, date=args.date,
                validity=args.validity, replace=args.replace, reason=args.reason,
                operator=args.operator)
        elif args.knowledge_command == "remedy":
            if args.remedy_command == "add":
                payload = json.loads(args.record)
                result = service.remedies.add_remedy(payload, operator=args.operator)
            else:
                result = service.remedies.review_remedy(
                    args.id, args.status, reviewer=args.reviewer,
                    reason=args.reason)
        else:
            tags = {"dataset_id": args.dataset,
                    "mechanism": args.mechanism,
                    "failure_signature": args.failure_signature,
                    "field_generation": args.field_generation,
                    "scope": {"region": args.region, "delay": args.delay,
                              "universe": args.universe}}
            result = service.evidence.search_evidence(
                tags, k=args.limit, query_text=args.text,
                include_history=args.include_history)
        return result if isinstance(result, dict) else {"items": result}
