"""Assemble task management without starting it in a constructor."""

from alpha_research.application.queries.service import QueryService
from alpha_research.application.service import ResearchApplication
from alpha_research.application.task_configuration import TaskConfiguration
from alpha_research.application.profile_build_state import ProfilePlanStore
from alpha_research.application.profile_planning import admit_profile_plan
from alpha_research.integrations.process.launcher import SubprocessLauncher
from alpha_research.orchestration.admission.service import AdmissionService
from alpha_research.orchestration.recovery.task_resume import TaskRecoveryPlanner
from alpha_research.orchestration.tasks.repository import TaskRepository
from alpha_research.orchestration.tasks.supervisor import TaskSupervisor
from alpha_research.state.migrations.tasks import TaskSchemaMigration
from alpha_research.application.research_ownership import (
    ResearchOwnershipInspector,
    ResearchOwnershipMigration,
)


def build_task_application(root, arguments, runtime, project, *, launcher=None):
    def profile_admission(task, selection, snapshot, task_id, *, existing):
        catalog = runtime.local_profile_catalog()
        admit_profile_plan(ProfilePlanStore(root), catalog, task, selection, snapshot,
                           task_id, existing=existing)

    tasks = TaskRepository(root)
    configuration = TaskConfiguration(root=root, arguments=arguments)
    supervisor = TaskSupervisor(
        tasks=tasks,
        admission=AdmissionService(runtime=runtime, tasks=tasks),
        launcher=launcher or SubprocessLauncher(project=project, tasks=tasks),
        configuration=configuration,
        recovery=TaskRecoveryPlanner(),
        migrations=TaskSchemaMigration(tasks),
    )
    return ResearchApplication(
        profile_admission=profile_admission,
        supervisor=supervisor,
        configuration=configuration,
        queries=QueryService(root=root, tasks=tasks, runtime=runtime),
        ownership=ResearchOwnershipInspector(root),
        ownership_migration=ResearchOwnershipMigration(tasks),
    )
