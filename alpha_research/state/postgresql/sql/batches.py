"""PostgreSQL statements for batches."""

from . import Statement


SCHEDULE_CURSOR = Statement("SELECT ar.schedule_cursor(%s,%s,%s::jsonb) AS result")
REGULAR_SCOPE_INPUT = Statement("SELECT ar.regular_scope_input(%s,%s,%s::jsonb) AS result")
SAVE_REGULAR_SCOPE = Statement("SELECT ar.save_regular_scope(%s,%s,%s::jsonb,%s) AS result")
NATIVE_EVIDENCE = Statement("SELECT ar.native_evidence(%s,%s,%s::jsonb,%s) AS result")
RESERVE_REGULAR = Statement("SELECT ar.reserve_regular(%s,%s,%s::jsonb,%s,%s,%s::jsonb) AS result")
DISPATCH_PRESTUDY = Statement("SELECT ar.dispatch_prestudy(%s,%s,%s::jsonb,%s,%s,%s) AS result")
DATASET_SELECTION = Statement("SELECT ar.dataset_selection(%s,%s,%s::jsonb,%s) AS result")
RECOVERY_CHILD = Statement("SELECT ar.recovery_child(%s,%s,%s::jsonb,%s) AS result")
OPEN_CHILD = Statement("SELECT ar.open_child(%s,%s,%s::jsonb,%s,%s::uuid,%s,%s::integer) AS result")
START_NATIVE = Statement("SELECT ar.start_native(%s,%s,%s::jsonb,%s::jsonb,%s::uuid) AS result")
NATIVE_ACTION = Statement("SELECT ar.native_action(%s,%s,%s::jsonb,%s,%s,%s::jsonb) AS result")
GENERATION_PLAN = Statement("SELECT ar.generation_plan(%s,%s,%s::jsonb,%s,%s::bytea) AS result")
GENERATION_PROGRESS = Statement(
    "SELECT ar.generation_progress(%s,%s,%s::jsonb,%s,%s::integer,%s::bytea) AS result"
)
COMPLETE_POSITION = Statement(
    "SELECT ar.complete_position(%s,%s,%s::jsonb,%s,%s::bigint,%s::bigint,%s::jsonb) AS result"
)
BATCH_ATTRIBUTIONS = Statement("SELECT ar.batch_attributions(%s,%s,%s::jsonb,%s) AS result")
COMPLETE_SCOPE = Statement("SELECT ar.complete_scope(%s,%s,%s::jsonb,%s) AS result")
CHANGE_POSITION = Statement("SELECT ar.change_position(%s,%s,%s::jsonb,%s,%s::bigint,%s,%s) AS result")
DISPATCH_POSITION = Statement("SELECT ar.dispatch_position(%s,%s,%s::jsonb,%s,%s,%s) AS result")
DISPATCH_REGULAR = Statement(
    "SELECT ar.dispatch_regular(%s,%s,%s::jsonb,%s,%s::bigint,%s,%s::uuid,%s,%s) AS result"
)
