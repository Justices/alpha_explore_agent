"""PostgreSQL statements for tasks."""

from . import Statement


WORKBENCH_PAGE = Statement("SELECT ar.workbench_page(%s,%s,%s,%s,%s::bigint,%s::integer) AS result")
DIAGNOSTIC_FACTS = Statement("SELECT ar.diagnostic_facts(%s,%s,%s::jsonb,%s) AS result")
BROWSER_PAGE = Statement("SELECT ar.browser_page(%s,%s,%s,%s,%s,%s::jsonb) AS result")
ALPHA_BROWSER = Statement("SELECT ar.alpha_browser(%s,%s,%s,%s,%s::jsonb) AS result")
OPERATION_RECEIPT = Statement("SELECT ar.operation_receipt(%s,%s,%s) AS result")
VISIBLE_ASSESSMENTS = Statement("SELECT ar.visible_assessments(%s,%s,%s,%s::bigint,%s::integer) AS result")
TASK_SNAPSHOT = Statement("SELECT ar.task_snapshot(%s,%s,%s) AS result")
OBSERVE_LAUNCH = Statement("SELECT ar.observe_launch(%s,%s,%s,%s) AS result")
TASK_MODEL_TOTALS = Statement("SELECT ar.task_model_totals(%s,%s,%s) AS result")
RUNTIME_STATUS = Statement("SELECT ar.runtime_status(%s,%s) AS result")
WAITING_TASKS = Statement("SELECT * FROM ar.waiting_tasks(%s,%s)")
TASK_BATCHES = Statement("SELECT ar.task_batches(%s,%s,%s,%s::bigint,%s::integer) AS result")
BIND_RUNTIME = Statement("SELECT ar.bind_runtime(%s,%s,%s) AS result")
CONSENT_SNAPSHOT = Statement("SELECT coalesce(ar.consent_snapshot(%s,%s,%s),'{}') AS result")
WORKER_INPUT = Statement("SELECT ar.worker_input(%s,%s,%s::jsonb) AS result")
QUEUE_CONTROL = Statement("SELECT ar.control_queue(%s,%s,%s,%s,%s::bigint) AS result")
QUEUE_RECEIPT = Statement("SELECT ar.queue_receipt(%s,%s,%s) AS result")
ORIGINAL_OPERATION = Statement("SELECT coalesce(ar.original_operation(%s,%s,%s),'{}') AS result")
# Two-key transaction locks cannot conflict with the single-key Runtime owner lock.
LOCK_RESEARCH_ADMISSION = Statement("""
    SELECT pg_advisory_xact_lock(hashtext('ar.research_admission'), hashtext(%s::text || ':' || %s::text))
""")
DISPOSITION_RECEIPT = Statement("SELECT ar.disposition_receipt(%s,%s,%s,%s) AS result")
ACTION_RECEIPT = Statement("SELECT ar.action_receipt(%s,%s,%s,%s) AS result")
CONFIRM_LAUNCH = Statement("SELECT ar.confirm_launch(%s,%s,%s,%s,%s,%s::bigint,%s) AS result")
RENAME_TASK = Statement("SELECT ar.rename_task(%s,%s,%s::jsonb,%s) AS result")
ADMIT_RESEARCH = Statement("SELECT ar.admit_research(%s,%s,%s::jsonb,%s,%s,%s) AS result")
REQUEUE_TASK = Statement("SELECT ar.requeue_task(%s,%s,%s::jsonb,%s,%s) AS result")
CLAIM_LAUNCH = Statement("SELECT ar.claim_launch(%s,%s,%s::jsonb,%s,%s::bigint,%s) AS result")
PREPARE_LAUNCH = Statement("SELECT ar.prepare_launch(%s,%s,%s::jsonb,%s,%s::integer) AS result")
ADVANCE_SESSION = Statement("SELECT ar.advance_session(%s,%s,%s::jsonb,%s,%s,%s::bytea) AS result")
STOP_TASK = Statement("SELECT ar.stop_task(%s,%s,%s::jsonb,%s) AS result")
MARK_LAUNCH_UNKNOWN = Statement("SELECT ar.mark_launch_unknown(%s,%s,%s::jsonb,%s,%s) AS result")
CLOSE_LAUNCH = Statement("SELECT ar.close_launch(%s,%s,%s::jsonb,%s,%s) AS result")
