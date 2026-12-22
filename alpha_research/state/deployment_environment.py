"""Deployment-only database settings must stay out of child process environments."""


def without_database_settings(environment):
    return {
        name: value for name, value in environment.items()
        if not name.upper().startswith("ALPHA_RESEARCH_DB_")
        and name.upper() not in {"PGPASSWORD", "PGPASSFILE", "PGSERVICE", "PGSERVICEFILE", "PGSSLKEY"}
    }
