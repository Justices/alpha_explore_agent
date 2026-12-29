"""PostgreSQL statements for profiles."""

from . import Statement


LOAD_PLAN = Statement("SELECT ar.load_plan(%s,%s,%s) AS result")
PRESTUDY_FAILURE = Statement("SELECT ar.record_prestudy_failure(%s,%s,%s,%s,%s) AS result")
PRESTUDY_RECEIPT = Statement("SELECT ar.prestudy_receipt(%s,%s,%s) AS result")
SAVE_PLAN = Statement("SELECT ar.save_plan(%s,%s,%s) AS result")
ACCEPT_PLAN = Statement("SELECT ar.accept_plan(%s,%s,%s,%s,%s::uuid,%s::integer) AS result")
PROFILE_RECORD = Statement("SELECT ar.profile_record(%s,%s,%s,%s) AS result")
PLAN_CATALOG = Statement("SELECT ar.plan_catalog(%s,%s,%s) AS result")
PROFILE_STEP = Statement("SELECT ar.profile_step(%s,%s,%s::jsonb,%s,%s::jsonb) AS result")
PROFILE_PROGRESS = Statement("SELECT ar.profile_progress(%s,%s,%s,%s) AS result")
PROFILE_EXPAND = Statement("SELECT ar.profile_expand(%s,%s,%s::jsonb,%s,%s::jsonb) AS result")
PROFILE_USAGE = Statement("SELECT ar.profile_usage(%s,%s,%s::jsonb) AS result")
PROFILE_PUBLISH = Statement("SELECT ar.profile_publish(%s,%s,%s::jsonb,%s,%s) AS result")
