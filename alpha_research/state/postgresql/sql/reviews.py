"""PostgreSQL statements for reviews."""

from . import Statement


TASK_GOAL = Statement("""
    WITH bound AS (SELECT %s::uuid account,%s::uuid project,%s::text task)
    SELECT ar.task_snapshot(account,project,task) || jsonb_build_object(
        'goal_facts',ar.task_goal_facts(account,project,task)) AS result FROM bound
""")
FEEDBACK_PAGE = Statement("SELECT ar.feedback_page(%s,%s,%s,%s::uuid,%s::integer) AS result")
FEEDBACK_DECISION = Statement("SELECT ar.feedback_decision(%s,%s,%s::uuid,%s::jsonb) AS result")
ADVISORY_OBSERVATION = Statement("SELECT ar.advisory_observation(%s,%s,%s::uuid) AS result")
PUBLISH_ADVISORY = Statement("SELECT ar.publish_advisory(%s,%s,%s::uuid,%s,%s) AS result")
CURRENT_ASSESSMENTS = Statement(
    "SELECT ar.current_assessments(%s,%s,%s,%s::jsonb,%s,%s::bigint,%s::integer) AS result"
)
SAVE_REVIEW = Statement("SELECT ar.save_review(%s,%s,%s::uuid,%s::uuid,%s) AS result")
REVIEW_BASIS = Statement("SELECT ar.review_basis(%s,%s,%s::uuid,%s::uuid,%s) AS result")
