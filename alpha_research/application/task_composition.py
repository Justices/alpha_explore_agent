"""Assemble task management without starting it in a constructor."""

from contextlib import ExitStack, closing, contextmanager
from functools import partial
from threading import RLock

from alpha_research.application.launch_handoff import DeliveryGate
from alpha_research.application.database_execution import DatabaseExecution
from alpha_research.application.database import ResearchDatabases, database_scope, uses_brain_login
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
from alpha_research.state.postgresql.model_calls import ModelDecisionStore, ProfileDecisionReader
from alpha_research.state.postgresql.tasks import TaskQueries, TaskSupervisorStore
from alpha_research.application.task_configuration import TaskConfiguration
from alpha_research.application.task_recovery import TaskControls, TaskObservation, TaskDispositions


@contextmanager
def open_knowledge_journal(*, environment=None, databases=None):
    with database_scope(environment, databases) as db:
        yield KnowledgeJournal(db.role("REVIEW"))


@contextmanager
def open_database_feedback(batch_id, *, environment=None, databases=None):
    with open_knowledge_journal(environment=environment, databases=databases) as journal:
        yield FeedbackProposalStore(journal, batch_id)


@contextmanager
def open_offline_checkpoints(*, environment=None):
    with database_scope(environment) as db:
        if db.binding.source_type not in {"SYNTHETIC", "OFFLINE_DOMAIN_MOCK"}:
            from alpha_research.domain.catalog_storage import CatalogStorageError
            raise CatalogStorageError("OFFLINE_BINDING_REQUIRED")
        yield OfflineCheckpoints(db.role("OFFLINE"))


@contextmanager
def open_database_supervisor(*, environment=None, databases=None):
    with database_scope(environment, databases) as db:
        control = partial(db.role, "CONTROL") if db.available("CONTROL") else None
        check = TaskQueries(db.role("TASK_READ")).check_registration if db.available("TASK_READ") else None
        yield TaskSupervisorStore(db.role("SUPERVISOR"), control=control, check_registration=check)


@contextmanager
def open_database_batches(*, environment=None, databases=None):
    with database_scope(environment, databases) as db:
        yield RegularBatchStore(db.role("DISPATCH"), discover_schedule, continuation_checkpoint)


@contextmanager
def open_database_calls(*, configuration, environment=None, databases=None):
    with database_scope(environment, databases) as db:
        yield RecordedDecisions(ModelDecisionStore(db.role("MODEL")), configuration)


def model_receipt(task_id, call_id, reason):
    with database_scope() as db:
        return ModelDecisionStore(db.role("MODEL")).receipt(task_id, call_id, reason)


@contextmanager
def open_database_simulations(*, runtime, environment=None, databases=None, approve_submission=None, revoked=None,
                              allow_tags=True, handoff=None, group_role="RUNTIME"):
    if handoff is None and revoked is not None:
        handoff = DeliveryGate(RLock(), revoked).handoff
    with database_scope(environment, databases) as db:
        yield DatabaseGroups(SimulationStore(db.role(group_role)), runtime, db.binding,
                             transport=runtime.transport, account_namespace=runtime.account_namespace,
                             approve_submission=approve_submission, revoked=revoked, handoff=handoff,
                             acknowledgements=runtime.acknowledgements,
                             tags=SimulationStore(db.role("TAGS")) if allow_tags and db.available("TAGS") else None)


@contextmanager
def open_database_execution(*, runtime, configuration, environment=None, approve_submission=None, revoked=None):
    with (database_scope(environment) as db,
          open_database_calls(configuration=configuration, databases=db) as calls,
          open_database_simulations(runtime=runtime, databases=db, approve_submission=approve_submission,
                                    revoked=revoked) as groups):
        yield DatabaseExecution(calls, groups)


@contextmanager
def open_database_reviews(*, configuration, environment=None, databases=None):
    with database_scope(environment, databases) as db:
        yield RecordedReviews(ReviewStore(db.role("REVIEW")), configuration, db.binding.account_namespace)


@contextmanager
def open_database_profiles(*, environment=None, databases=None):
    with database_scope(environment, databases) as db:
        profile = db.role("PROFILE")
        yield DatabaseProfiles(ProfileStore(profile, db.binding), partial(open_database_calls, databases=db),
                               ProfileDecisionReader(profile))


@contextmanager
def open_database_tasks(*, environment=None, databases=None):
    with database_scope(environment, databases) as db:
        yield TaskQueries(db.role("TASK_READ"))


def _observation(db, runtime):
    if runtime is None or not db.available("OBSERVER"):
        return None

    def observe(snapshot):
        groups = DatabaseGroups(SimulationStore(db.role("OBSERVER")), runtime, db.binding,
                                transport=runtime.transport, account_namespace=runtime.account_namespace)
        return groups.observe_task(snapshot)
    return observe


def observation_service(db, runtime):
    return TaskObservation(TaskQueries(db.role("TASK_READ")), _observation(db, runtime))


def control_service(db):
    return TaskControls(TaskQueries(db.role("TASK_READ")), TaskSupervisorStore(db.role("SUPERVISOR")))


def disposition_service(db):
    return TaskDispositions(TaskQueries(db.role("TASK_READ")),
                            SimulationStore(db.role("DISPOSITION")).dispose,
                            SimulationStore(db.role("SUPERVISOR")).settle_disposed)


@contextmanager
def database_application(arguments=(), *, runtime=None, environment=None, model_factory=None, databases=None,
                         drain_on_exit=False):
    from alpha_research.application.catalog_composition import open_catalog_maintenance, open_catalog_queries
    from alpha_research.application.database_application import DatabaseApplication
    from alpha_research.application.database_catalog import DatabaseCatalog
    from alpha_research.application.database_research import ResearchWorker, research_run_type
    from alpha_research.application.regular_research_run import RegularResearchRun
    from alpha_research.application.research_knowledge import ResearchKnowledge
    from alpha_research.domain.catalog_storage import CatalogStorageError
    from alpha_research.domain.task_execution import TaskStorageError
    from alpha_research.state.postgresql.knowledge import KnowledgeStore
    from alpha_research.application.task_actions import required_roles
    from alpha_research.application.database_supervisor import DatabaseSupervisor
    from alpha_research.application.model_factory import build_model_runtime
    from alpha_research.integrations.brain.runtime.database_account import DatabaseAccount

    with ExitStack() as stack:
        runtime = runtime or stack.enter_context(closing(DatabaseAccount(environment=environment)))
        if databases is None and uses_brain_login(environment):
            db = stack.enter_context(closing(ResearchDatabases.for_brain(runtime, environment)))
        else:
            db = stack.enter_context(database_scope(environment, databases))
        db.preflight()
        configuration = TaskConfiguration(arguments=arguments)
        catalog = DatabaseCatalog(partial(open_catalog_queries, databases=db),
                                  partial(open_catalog_maintenance, databases=db), runtime)
        reader = stack.enter_context(open_database_tasks(databases=db))
        writer = stack.enter_context(open_database_supervisor(databases=db))
        profiles = partial(open_database_profiles, databases=db)

        def capture_knowledge(*, scope, dataset_id, fields):
            try:
                store = KnowledgeStore(db.role("TASK_READ"), db.binding)
                sources = store.field_sources(scope, dataset_id, fields)
                return ResearchKnowledge(store).capture_profiles(scope=scope, dataset_id=dataset_id,
                                                                  fields=fields, profiles=sources)
            except (CatalogStorageError, TaskStorageError, ValueError, KeyError, TypeError):
                return {"status": "UNAVAILABLE", "items": [], "advisory_only": True}

        @contextmanager
        def execution(config, inputs, delivery):
            command = inputs["command"]
            roles = required_roles(command, inputs.get("scope") or inputs.get("target"), mode=inputs["mode"])
            can_send = command in {"start", "resume", "continue", "intent"}
            with ExitStack() as resources:
                batches = resources.enter_context(open_database_batches(databases=db)) if "DISPATCH" in roles else None
                reader_role = next((role for role in ("RUNTIME", "DISPATCH", "TAGS", "REVIEW") if role in roles), None)
                groups = (resources.enter_context(open_database_simulations(
                    runtime=runtime, databases=db, allow_tags="TAGS" in roles, group_role=reader_role,
                    approve_submission=writer.approve_submission if can_send else None,
                    revoked=delivery.revoked, handoff=delivery.handoff)) if reader_role else None)
                calls = (resources.enter_context(open_database_calls(configuration=config, databases=db))
                         if "MODEL" in roles and config.get("model") else None)
                reviews = (resources.enter_context(open_database_reviews(configuration=config, databases=db))
                           if "REVIEW" in roles else None)
                run_type = research_run_type(inputs["mode"])
                options = {}
                if run_type is RegularResearchRun:
                    options.update(read_decision=calls.recorded if calls else None, knowledge=capture_knowledge)
                yield partial(run_type, schedule=batches, groups=groups, worker=DatabaseExecution(calls, groups),
                              reviews=reviews, **options)

        def dispose(request):
            return SimulationStore(db.role("DISPOSITION")).dispose(request)

        def settle(snapshot):
            return SimulationStore(db.role("SUPERVISOR")).settle_disposed(snapshot)

        worker = ResearchWorker(catalog, reader, configuration, profiles, execution, model_factory or build_model_runtime,
                                qualify=runtime.qualification, account_namespace=runtime.account_namespace,
                                delivery=lambda grant: supervisor.delivery_for(grant))
        supervisor = DatabaseSupervisor(
            reader, writer, runtime.runtime_id, worker.run,
            observe=_observation(db, runtime), available=db.available,
            receipts=runtime.acknowledgements, runtime_closing=runtime.is_closing,
            dispose=dispose if db.available("DISPOSITION") else None, settle=settle)
        try:
            yield DatabaseApplication(supervisor, configuration, catalog, profiles, register=writer, receipts=reader,
                                      identify=runtime.account_namespace, replace_credentials=runtime.replace_credentials)
        except (KeyboardInterrupt, SystemExit):
            drain_on_exit = False
            raise
        finally:
            if drain_on_exit:
                supervisor.drain(resources=stack)
            else:
                supervisor.close(resources=stack)
