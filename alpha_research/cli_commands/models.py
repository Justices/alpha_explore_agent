"""Offline registration inspection and database-backed model receipts."""

from contextlib import closing

from alpha_research.agents.doctor import check_registered_roles
from alpha_research.agents.inspect import inspect_roles
from alpha_research.agents.registry import describe_registry, load_registry, select_registered_backends, load_role_profile
from alpha_research.application.database import open_database
from alpha_research.application.task_composition import open_database_tasks
from alpha_research.application.task_configuration import initialize_research_config, registry_path
from alpha_research.domain.task_execution import required_id, TaskStorageError
from alpha_research.domain.inline_secrets import refuse_inline_secrets
from alpha_research.state.postgresql.model_calls import ModelDecisionStore


def run_models_command(args, arguments):
    action = args.models_action
    if action in {"list", "inspect", "doctor"}:
        registered = load_registry(registry_path(arguments))
        if action == "list":
            return describe_registry(registered)
        selection = {k: v for k, v in (("research_lead", args.lead), ("research_executor", args.executor)) if v}
        if selection and len(selection) != 2:
            raise TaskStorageError("assign every configured role")
        config = None if selection else initialize_research_config(arguments)
        effective = select_registered_backends(load_role_profile(config), registered, assignments=selection or None)
        report = inspect_roles(effective, []) if action == "inspect" else check_registered_roles(effective)
        return dict(report, selected_registrations=selection)
    task_id = required_id(args.research_id)
    if action == "budget":
        with open_database_tasks() as reader:
            row = reader.model_totals(task_id)
        return dict(row, attempts=row["calls"], blocked=bool(row["in_flight"] or row["unknown"]),
                    reported_tokens=(row["reported_input"] or 0) + (row["reported_output"] or 0))
    reason = required_id(args.reason) if action == "acknowledge-unknown" else None
    refuse_inline_secrets(reason)
    with closing(open_database("MODEL", None)[1]) as db:
        return ModelDecisionStore(db).receipt(task_id, required_id(args.call_id), reason)
