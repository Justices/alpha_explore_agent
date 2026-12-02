"""Application-level composition of research setup and execution."""
from alpha_research.application.research_setup import prepare_research_session
from alpha_research.application.research_execution import execute_research_command


def run_research_runtime(args, root, identity, registry_path,
                         registry_assignments, dependencies):
    session = prepare_research_session(
        args, root, identity, registry_path, registry_assignments, dependencies)
    if isinstance(session, int):
        return session
    return execute_research_command(args, root, session)
