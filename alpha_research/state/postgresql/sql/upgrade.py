"""In-place upgrade from the approved pre-registry deployment, after isolated restore."""

import re
from . import Statement


def lock_business(tables):
    # Only callers within the migration adapter supply the fixed research collection names.
    return Statement("LOCK TABLE " + ",".join("ar." + name for name in tables) + " IN ACCESS EXCLUSIVE MODE NOWAIT")


def pre_registry():
    """Refresh the same declarations as a fresh installation. Refuse unexpected script shapes."""
    yield Statement("""
        SET LOCAL search_path=ar,pg_catalog;
        ALTER TABLE ar.platform_account ADD COLUMN queue_revision bigint NOT NULL DEFAULT 0
            CHECK(queue_revision>=0);
        COMMENT ON COLUMN ar.platform_account.queue_revision IS '账号暂停和解除的独立修订，不受 Runtime 绑定影响';
        DROP FUNCTION ar.bump_task(ar.research_task,text,text);
        DROP FUNCTION ar.queue_generation(ar.research_task,ar.research_run,text,text);
        DROP FUNCTION ar.pause_runtime(uuid,uuid,boolean);
        DROP FUNCTION ar.unsent_group(uuid,uuid,jsonb,jsonb,text);
    """)


def refresh(roles, scripts):
    yield Statement("SET LOCAL search_path=ar,pg_catalog")
    yield Statement("REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA ar FROM PUBLIC," + ",".join(roles))
    # An older registration may still contain retired overloads, views and grants.
    yield Statement("""
        DROP FUNCTION IF EXISTS ar.reserve_model_decision(uuid,uuid,jsonb,bytea,bytea,text,text[],bytea),
            ar.consent_snapshot(uuid,uuid,text), ar.visible_assessments(uuid,uuid,text,bigint,integer),
            ar.lookup_note(uuid,uuid,text,text), ar.rule_sources(uuid,uuid), ar.batch_session_ids(uuid,text),
            ar.correct_usage(uuid,uuid,bytea), ar.mark_launch_unknown(uuid,uuid,jsonb,uuid,text);
        DROP VIEW IF EXISTS ar.manual_case, ar.manual_alpha, ar.theme_recommendations,
            ar.plan_progress, ar.dataset_work, ar.simulation_summary, ar.field_results;
    """)
    # Keep tables and original receipts intact. Compare the catalog with a fresh installation.
    objects = re.compile(r"^CREATE (?:FUNCTION\b.*?\$\$;|VIEW\b.*?;)", re.M | re.S)
    for name, body in scripts:
        if name == "research_schema":
            declarations = objects.findall(body)
            if len(declarations) != len(re.findall(r"^CREATE (?:FUNCTION|VIEW)\b", body, re.M)):
                raise ValueError("Unrecognized schema declaration")
            declarations.extend(re.findall(
                r"^COMMENT ON (?:TABLE project|COLUMN model_call\.(?:session_info|call_task)) IS .*?;$", body, re.M
            ))
            body = "\n".join(declarations)
        yield Statement(re.sub(r"^CREATE (FUNCTION|VIEW) ", r"CREATE OR REPLACE \1 ", body, flags=re.M))
    yield Statement("REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA ar FROM PUBLIC")
