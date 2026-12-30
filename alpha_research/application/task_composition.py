"""Assemble task management without starting it in a constructor."""

from contextlib import ExitStack, closing, contextmanager

from alpha_research.application.database_execution import DatabaseExecution
from alpha_research.application.database import open_database
from alpha_research.application.database_profiles import DatabaseProfiles
from alpha_research.state.postgresql.profiles import ProfileStore
from alpha_research.state.postgresql.offline import OfflineCheckpoints
from alpha_research.state.postgresql.knowledge_journal import KnowledgeJournal
from alpha_research.knowledge.research_feedback import FeedbackProposalStore
from alpha_research.application.database_reviews import RecordedReviews
from alpha_research.state.postgresql.reviews import ReviewStore
from alpha_research.application.database_model import RecordedDecisions
from alpha_research.application.database_schedule import continuation_checkpoint, discover_schedule
from alpha_research.integrations.brain.runtime.database_groups import DatabaseGroups
from alpha_research.state.postgresql.simulations import SimulationStore
from alpha_research.state.postgresql.batches import RegularBatchStore
from alpha_research.state.postgresql.model_calls import ModelDecisionStore
from alpha_research.state.postgresql.tasks import TaskQueries, TaskSupervisorStore
from alpha_research.application.task_configuration import TaskConfiguration


@contextmanager
def open_knowledge_journal(*, environment=None):
    _, database = open_database("REVIEW", environment)
    with closing(database):
        yield KnowledgeJournal(database)


@contextmanager
def open_database_feedback(batch_id, *, environment=None):
    with open_knowledge_journal(environment=environment) as journal:
        yield FeedbackProposalStore(journal, batch_id)


@contextmanager
def open_offline_checkpoints(*, environment=None):
    binding, database = open_database("OFFLINE", environment)
    with closing(database):
        if binding.source_type not in {"SYNTHETIC", "OFFLINE_DOMAIN_MOCK"}:
            from alpha_research.domain.catalog_storage import CatalogStorageError
            raise CatalogStorageError("OFFLINE_BINDING_REQUIRED")
        yield OfflineCheckpoints(database)


@contextmanager
def open_database_supervisor(*, environment=None):
    _, database = open_database("SUPERVISOR", environment)
    with closing(database):
        yield TaskSupervisorStore(database)


@contextmanager
def open_database_batches(*, environment=None):
    _, database = open_database("DISPATCH", environment)
    with closing(database):
        yield RegularBatchStore(database, discover_schedule, continuation_checkpoint)


@contextmanager
def open_database_calls(*, configuration, environment=None):
    _, database = open_database("MODEL", environment)
    with closing(database):
        yield RecordedDecisions(ModelDecisionStore(database), configuration)


@contextmanager
def open_database_simulations(*, runtime, environment=None):
    binding, database = open_database("RUNTIME", environment)
    with closing(database):
        yield DatabaseGroups(SimulationStore(database), runtime, binding, transport=runtime.transport,
                             account_namespace=runtime.account_namespace)


@contextmanager
def open_database_execution(*, runtime, configuration, environment=None):
    """Compose a worker without supervision, manual write, export or deletion privileges."""
    with ExitStack() as resources:
        calls = resources.enter_context(open_database_calls(configuration=configuration, environment=environment))
        groups = resources.enter_context(open_database_simulations(runtime=runtime, environment=environment))
        yield DatabaseExecution(calls, groups)


@contextmanager
def open_database_reviews(*, configuration, environment=None):
    binding, database = open_database("REVIEW", environment)
    with closing(database):
        yield RecordedReviews(ReviewStore(database), configuration, binding.account_namespace)


@contextmanager
def open_database_profiles(*, environment=None):
    from functools import partial

    binding, database = open_database("PROFILE", environment)
    with closing(database):
        yield DatabaseProfiles(ProfileStore(database, binding), partial(open_database_calls, environment=environment))


@contextmanager
def open_database_tasks(*, environment=None):
    _, database = open_database("TASK_READ", environment)
    with closing(database):
        yield TaskQueries(database)


@contextmanager
def database_application(arguments=(), *, runtime=None, environment=None, model_factory=None):
    from functools import partial

    from alpha_research.application.catalog_composition import open_catalog_maintenance, open_catalog_queries
    from alpha_research.application.database_application import DatabaseApplication
    from alpha_research.application.database_catalog import DatabaseCatalog
    from alpha_research.application.database_research import ResearchWorker
    from alpha_research.application.database_supervisor import DatabaseSupervisor
    from alpha_research.application.model_factory import build_model_runtime
    from alpha_research.application.research_knowledge import ResearchKnowledge
    from alpha_research.domain.catalog_storage import CatalogStorageError
    from alpha_research.state.postgresql.knowledge import KnowledgeStore
    from alpha_research.integrations.brain.runtime.database_account import DatabaseAccount

    with ExitStack() as stack:
        runtime = runtime or stack.enter_context(closing(DatabaseAccount(environment=environment)))
        configuration = TaskConfiguration(arguments=arguments)
        catalog = DatabaseCatalog(partial(open_catalog_queries, environment=environment),
                                  partial(open_catalog_maintenance, environment=environment), runtime)
        reader = stack.enter_context(open_database_tasks(environment=environment))
        writer = stack.enter_context(open_database_supervisor(environment=environment))
        profiles = partial(open_database_profiles, environment=environment)

        @contextmanager
        def execution(config):
            with ExitStack() as resources:
                batches = resources.enter_context(open_database_batches(environment=environment))
                groups = resources.enter_context(open_database_simulations(runtime=runtime, environment=environment))
                calls = (resources.enter_context(open_database_calls(configuration=config, environment=environment))
                         if config.get("model") else None)
                reviews = resources.enter_context(open_database_reviews(configuration=config, environment=environment))
                yield batches, groups, DatabaseExecution(calls, groups), reviews

        def capture_knowledge(**values):
            try:
                binding, database = open_database("TASK_READ", environment)
                with closing(database):
                    return ResearchKnowledge(KnowledgeStore(database, binding)).capture_profiles(**values)
            except CatalogStorageError:
                return {"status": "UNAVAILABLE", "items": [], "advisory_only": True}

        worker = ResearchWorker(catalog, reader, configuration, profiles, execution,
                                model_factory or build_model_runtime, knowledge=capture_knowledge)
        supervisor = stack.enter_context(closing(DatabaseSupervisor(reader, writer, runtime.runtime_id, worker.run)))
        yield DatabaseApplication(supervisor, configuration, catalog, profiles)
