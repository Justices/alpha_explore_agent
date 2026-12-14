"""Compose explicit feedback inspection, retry and receiving-domain review."""
from alpha_research.application.feedback_review import RegularFeedbackReview
from alpha_research.knowledge.intelligence_repository import IntelligenceRepository
from alpha_research.orchestration.tasks.repository import TaskRepository
from alpha_research.state.project_layout import ProjectLayout


def feedback_command(workspace, request):
    common = {"action", "task_id", "batch_ref"}
    action = request.get("action")
    extras = {"inspect": {"after", "limit"}, "retry": {"phase"}, "accept": {"sha256", "review_note"}}
    if action not in extras or set(request) != common | extras[action]:
        raise ValueError("反馈操作参数无效")
    service = RegularFeedbackReview(TaskRepository(workspace.root), workspace.catalog,
        IntelligenceRepository(ProjectLayout.discover().catalog_root(workspace.root)))
    result = getattr(service, action)(**{key: value for key, value in request.items() if key != "action"})
    return (409 if result.get("status") == "CONFLICT" else 200), result
