"""Compose optional knowledge readers only for managed research workspaces."""
from alpha_research.application.feedback_evidence import ReviewedFeedbackEvidence
from alpha_research.application.native_research_knowledge import NativeResearchKnowledge
from alpha_research.application.research_knowledge import ResearchKnowledge
from alpha_research.knowledge.intelligence_repository import IntelligenceRepository
from alpha_research.orchestration.tasks.repository import TaskRepository
from alpha_research.state.project_layout import ProjectLayout
from alpha_research.state.task_workspace import task_identity


def compose_research_knowledge(root, gateway):
    identity = task_identity(root)
    if identity is None:
        return None, None
    shared, _ = identity
    knowledge = IntelligenceRepository(ProjectLayout.discover().catalog_root(shared))
    verify = ReviewedFeedbackEvidence(TaskRepository(shared)).verify
    return (ResearchKnowledge(knowledge, gateway, verify=verify),
            NativeResearchKnowledge(knowledge, gateway, verify))
